// Job search dashboard. Plain DOM, no framework, no HTML strings: every value
// from your files is set with textContent, so a job description can never
// run code here. Every write is a POST to this local server, which only
// changes files on this computer. Nothing here sends email or applies.
"use strict";

const TOKEN = document.querySelector('meta[name="dashboard-token"]').content;
const side = document.getElementById("side");
const main = document.getElementById("main");
const layer = document.getElementById("layer");
const toastEl = document.getElementById("toast");
// Below this width a list and its details take turns on screen (app.css has the same width).
const narrow = window.matchMedia("(max-width: 1180px)");
const MOD = /Mac|iPhone|iPad/.test(navigator.platform || "") ? "⌘" : "Ctrl";
const VIEWS = ["leads", "applications", "drafts", "filters", "search", "skills", "companies"];
const SETTINGS_VIEWS = new Set(["filters", "search", "skills", "companies"]);

const ui = {
  view: "leads", sub: "active", query: "",
  lead: null, app: null, draft: null, last: null, fit: "any", sort: "match", dirty: false,
  detail: false, reveal: false,
  overlay: null, pq: "", pi: 0,
};
let data = null;

// ---------- helpers ----------
function el(tag, attrs, ...children) {
  const node = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs || {})) {
    if (v === undefined || v === null || v === false) continue;
    if (k === "class") node.className = v;
    else if (k === "text") node.textContent = v;
    else if (k.startsWith("on")) node.addEventListener(k.slice(2), v);
    else node.setAttribute(k, v === true ? "" : String(v));
  }
  for (const child of children.flat(Infinity)) {
    if (child === null || child === undefined || child === false || child === "") continue;
    node.append(child instanceof Node ? child : document.createTextNode(String(child)));
  }
  return node;
}

function safeUrl(value) {
  try {
    const url = new URL(String(value));
    return url.protocol === "https:" || url.protocol === "http:" ? url.href : null;
  } catch (_) {
    return null;
  }
}

function humanize(value) {
  return String(value || "").replace(/_/g, " ");
}

function cap(value) {
  const s = humanize(value);
  return s ? s[0].toUpperCase() + s.slice(1) : "";
}

function parseDate(iso) {
  const m = /^(\d{4})-(\d{2})-(\d{2})/.exec(String(iso || ""));
  return m ? new Date(+m[1], +m[2] - 1, +m[3]) : null;
}

function shortDate(iso) {
  const d = parseDate(iso);
  return d ? d.toLocaleDateString(undefined, { month: "short", day: "numeric" }) : "";
}

function longDate(iso) {
  const d = parseDate(iso);
  return d ? d.toLocaleDateString(undefined, { day: "numeric", month: "short", year: "numeric" }) : null;
}

const kbd = (k) => el("kbd", { text: k });
const icon = (name) => el("span", { class: `i i-${name}`, "aria-hidden": "true" });
const st = (kind, label) => el("span", { class: `st st-${kind}`, role: "img", "aria-label": label, title: label });

function btn(label, key, onclick, kind, pressed) {
  return el("button", {
    type: "button", class: kind ? `btn ${kind}` : "btn", onclick,
    "aria-pressed": pressed === undefined ? null : pressed ? "true" : "false",
  }, label, key ? kbd(key) : null);
}

// A company's initial on a tint picked from its name, so the same company keeps its colour.
function avatar(name) {
  const text = String(name || "").trim();
  let hash = 0;
  for (const ch of text.toLowerCase()) hash = (hash * 31 + ch.codePointAt(0)) >>> 0;
  const node = el("span", { class: "avatar", "aria-hidden": "true", text: text ? [...text][0].toUpperCase() : "?" });
  node.style.setProperty("--h", String(hash % 360));
  return node;
}

// A row of tabs under the top bar. The sidebar holds the same links, so on a wide screen
// the row is hidden by the stylesheet; on a phone it replaces the sidebar's lists.
function tabs(label, items) {
  return el("nav", { class: "tabs", "aria-label": label }, items.map(([href, text, current, count]) =>
    el("a", { class: "tab", href, "aria-current": current ? "page" : null }, text,
      count === undefined ? null : el("span", { class: "count", text: String(count) }))));
}

function picker(label, options, value, onchange) {
  return el("span", { class: "picker" }, el("select", { "aria-label": label, onchange },
    options.map(([v, text]) => el("option", { value: v, selected: v === value ? true : null, text }))));
}

function postingButton(url) {
  const href = safeUrl(url);
  return href ? el("a", { class: "btn ghost", href, target: "_blank", rel: "noopener noreferrer" },
    "Open posting", el("span", { class: "ext", "aria-hidden": "true", text: "↗" })) : null;
}

// A link to the lead's row in Notion; only an https link on Notion's own hosts or a notion.site page.
function notionButton(url) {
  let href = null;
  try {
    const u = new URL(String(url || ""));
    const hosts = ["notion.so", "www.notion.so", "notion.com", "www.notion.com", "app.notion.com"];
    if (u.protocol === "https:" && (hosts.includes(u.hostname) || u.hostname.endsWith(".notion.site"))) href = u.href;
  } catch (_) { /* no link */ }
  return href ? el("a", { class: "btn ghost", href, target: "_blank", rel: "noopener noreferrer" },
    "Open in Notion", el("span", { class: "ext", "aria-hidden": "true", text: "↗" })) : null;
}

function empty(kind, title, text) {
  return el("div", { class: "empty" }, st(kind, title), el("p", { class: "empty-title", text: title }),
    text ? el("p", { class: "empty-text", text }) : null);
}

let toastTimer = 0;
function toast(message, bad) {
  toastEl.textContent = message;
  toastEl.className = bad ? "toast bad" : "toast";
  toastEl.hidden = false;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => { toastEl.hidden = true; }, 2800);
}

async function api(path, body) {
  // The token rides on every request; the server needs it for writes and for a fresh read of Notion.
  const opts = body === undefined ? { headers: { "X-Dashboard-Token": TOKEN } } : {
    method: "POST",
    headers: { "Content-Type": "application/json", "X-Dashboard-Token": TOKEN },
    body: JSON.stringify(body),
  };
  const res = await fetch(path, opts);
  const json = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(json.error || `request failed (${res.status})`);
  return json;
}

async function load(fresh) {
  try {
    data = await api(fresh ? "/api/state?fresh=1" : "/api/state");
  } catch (err) {
    main.replaceChildren(empty("fail", "Couldn't read your files", err.message));
    return;
  }
  render();
}

// ---------- shared pieces ----------
function topbar(crumbs, ...right) {
  return el("header", { class: "topbar" },
    el("div", { class: "crumbs" }, crumbs.filter(Boolean).map((c, i, all) => [
      i ? el("span", { class: "sep", "aria-hidden": "true", text: "›" }) : null,
      el("span", { class: i === all.length - 1 ? "cur" : null, text: c }),
    ])),
    el("div", { class: "top-right" }, right));
}

function searchBox(label) {
  const input = el("input", {
    id: "search", type: "search", placeholder: "Search", value: ui.query, "aria-label": label,
    autocomplete: "off", spellcheck: "false",
    oninput: (e) => { ui.query = e.target.value; ui.reveal = true; render(); },
    onkeydown: (e) => {
      if (e.key === "Escape") {
        e.preventDefault();
        e.stopPropagation();
        if (ui.query) { ui.query = ""; render(); } else e.target.blur();
      } else if (e.key === "ArrowDown" || e.key === "ArrowUp") {
        e.preventDefault();
        move(e.key === "ArrowDown" ? 1 : -1);
        render();
      } else if (e.key === "Enter") {
        e.preventDefault();
        e.target.blur();
        if (narrow.matches) { ui.detail = true; render(); }
      }
    },
  });
  return el("label", { class: "search" }, icon("search"), input, kbd("/"));
}

// items: the rows in display order; groups: [key, label, statusKind]
function groupedList(label, items, groupOf, groups, rowFn) {
  const list = el("div", { class: "list", role: "listbox", "aria-label": label });
  for (const [key, title, kind] of groups) {
    const rows = items.filter((i) => groupOf(i) === key);
    if (!rows.length) continue;
    list.append(el("div", { class: "group", role: "presentation" },
      kind ? st(kind, title) : icon("drafts"),
      el("span", { text: title }), el("span", { class: "g-count", text: String(rows.length) })));
    list.append(...rows.map(rowFn));
  }
  return list;
}

function row(selected, onclick, ...cells) {
  return el("div", { class: "row", role: "option", "aria-selected": selected ? "true" : "false", onclick }, cells);
}

function props(entries) {
  return el("dl", { class: "props" }, entries.filter(([, v]) => v !== null && v !== undefined && v !== "" &&
    !(Array.isArray(v) && !v.filter(Boolean).length)).map(([k, v]) => [el("dt", { text: k }), el("dd", {}, v)]));
}

function bullets(title, items) {
  const list = (items || []).filter(Boolean);
  return list.length ? el("section", { class: "d-sec" }, el("h3", { text: title }),
    el("ul", {}, list.map((t) => el("li", { text: t })))) : null;
}

function chips(title, items, kind) {
  const list = (items || []).filter(Boolean);
  return list.length ? el("section", { class: "d-sec" }, el("h3", { text: title }),
    el("div", { class: "chips" }, list.map((t) => el("span", { class: `chip ${kind}` },
      el("span", { class: "dot", "aria-hidden": "true" }), String(t))))) : null;
}

function backButton(label) {
  return el("button", { type: "button", class: "btn ghost back", onclick: () => { ui.detail = false; render(); } }, `‹ ${label}`);
}

function step(list, field, keyOf, delta) {
  if (!list.length) return;
  const i = list.findIndex((x) => keyOf(x) === ui[field]);
  const n = i < 0 ? 0 : Math.max(0, Math.min(list.length - 1, i + delta));
  ui[field] = keyOf(list[n]);
  ui.reveal = true;
}

// ---------- leads ----------
const LEAD_GROUPS = [
  ["shortlist", "Shortlisted", "shortlist"],
  ["open", "Open", "pass"],
  ["review", "Needs a look", "review"],
  ["fail", "Filtered out", "fail"],
  ["skip", "Skipped", "skip"],
];
const LEAD_VIEWS = [
  ["active", "Active", "pass", ["shortlist", "open", "review"]],
  ["shortlist", "Shortlisted", "shortlist", ["shortlist"]],
  ["review", "Needs a look", "review", ["review"]],
  ["fail", "Filtered out", "fail", ["fail"]],
  ["skip", "Skipped", "skip", ["skip"]],
  ["all", "All leads", "all", ["shortlist", "open", "review", "fail", "skip"]],
];
const GROUP_INFO = Object.fromEntries(LEAD_GROUPS.map(([k, label, kind]) => [k, { label, kind }]));
const REMOTE = {
  remote_open: ["Remote", "good"],
  remote_region_locked: ["Region locked", "warn"],
  hybrid_onsite: ["Hybrid or on-site", ""],
  unknown: ["Location unclear", "warn"],
};
const PER = { hour: "/hr", day: "/day", week: "/wk", month: "/mo", year: "/yr" };
// [value, label, the quick-fit bands it keeps]; the bands come from your fit_bands setting.
const FIT_FILTERS = [
  ["any", "Any fit", null],
  ["medium", "Medium or high fit", ["high", "medium"]],
  ["high", "High fit", ["high"]],
];

// [value, label]: how leads are ordered inside each group.
const SORTS = [
  ["match", "Best match"],
  ["pay", "Highest pay"],
  ["new", "Newest"],
];

// A lead's pay in your filter's currency and period (the top of its range), or null when unlisted.
function payValue(l) {
  const p = l.pay_mine;
  return p && (p.max ?? p.min) != null ? Number(p.max ?? p.min) : null;
}

function leadBucket(lead) {
  if (lead.user_decision === "skip") return "skip";
  if (lead.user_decision === "shortlist") return "shortlist";
  if (lead.filter_verdict === "fail") return "fail";
  if (lead.filter_verdict === "review") return "review";
  return "open";
}

function leadView(key) {
  return LEAD_VIEWS.find((v) => v[0] === key) || LEAD_VIEWS[0];
}

function matchesQuery(text) {
  const q = ui.query.trim().toLowerCase();
  return !q || text.toLowerCase().includes(q);
}

function sortLeads(list) {
  const order = { shortlist: 0, open: 1, review: 2, fail: 3, skip: 4 };
  const newest = (a, b) => String(b.posted_date || b.first_seen || "").localeCompare(String(a.posted_date || a.first_seen || ""));
  // Claude's rank decides first when there is one, then the keyword skills match.
  const match = (a, b) => (Number(b.rank_score) || 0) - (Number(a.rank_score) || 0) ||
    (Number(b.fit_score) || 0) - (Number(a.fit_score) || 0);
  // Highest pay first; a lead with no pay listed goes after every lead with one.
  const pay = (a, b) => (payValue(b) ?? -1) - (payValue(a) ?? -1);
  const within = ui.sort === "pay" ? [pay, match, newest] : ui.sort === "new" ? [newest, match] : [match, newest];
  return list.slice().sort((a, b) => order[leadBucket(a)] - order[leadBucket(b)] ||
    within.reduce((r, f) => r || f(a, b), 0));
}

function visibleLeads() {
  const buckets = leadView(ui.sub)[3];
  const bands = (FIT_FILTERS.find((f) => f[0] === ui.fit) || FIT_FILTERS[0])[2];
  return sortLeads(data.leads.filter((l) => buckets.includes(leadBucket(l)) &&
    (!bands || bands.includes(l.fit)) &&
    matchesQuery(`${l.title} ${l.company} ${l.location} ${l.role_type || ""} ${(l.fit_matched || []).join(" ")}`)));
}

function currentLead() {
  return data && ui.view === "leads" ? visibleLeads().find((l) => l.key === ui.lead) || null : null;
}

function payText(pay) {
  if (!pay || (pay.min == null && pay.max == null)) return null;
  const fmt = (n) => Number(n).toLocaleString();
  const range = pay.max != null && pay.min != null && pay.max !== pay.min
    ? `${fmt(pay.min)}–${fmt(pay.max)}` : fmt(pay.min ?? pay.max);
  return `${pay.currency || ""} ${range}${pay.period ? " a " + pay.period : ""}`.trim();
}

function payShort(pay) {
  if (!pay || (pay.min == null && pay.max == null)) return null;
  const c = (n) => Number(n).toLocaleString(undefined, { notation: "compact", maximumFractionDigits: 1 });
  const range = pay.max != null && pay.min != null && pay.max !== pay.min ? `${c(pay.min)}–${c(pay.max)}` : c(pay.min ?? pay.max);
  return `${pay.currency || ""} ${range}${PER[pay.period] || ""}`.trim();
}

function leadPay(l, short) {
  return (short ? payShort(l.pay) : payText(l.pay)) || (typeof l.salary === "string" && l.salary.trim()) || null;
}

// The pay in your own currency and period, when the posting gave it in another.
function payMineText(l) {
  const p = l.pay_mine;
  if (!p || !l.pay || (l.pay.currency === p.currency && l.pay.period === p.period)) return null;
  return `About ${payText(p)}`;
}

// The skills match from tools/fit_score.py, 0 to 100, as a small meter, coloured by the lead's
// quick-fit band (high, medium or low), which your fit_bands setting decides.
function fitMeter(score, band, withNumber) {
  if (typeof score !== "number") {
    return withNumber ? el("span", { class: "faint", text: "No score yet" }) : el("span", { class: "fit", "aria-hidden": "true" });
  }
  const n = Math.max(0, Math.min(100, Math.round(score)));
  const label = `Skills match ${n} of 100`;
  const ring = el("span", { class: "fit-ring", "aria-hidden": "true" });
  ring.style.setProperty("--p", String(n));
  const tone = { high: "hi", medium: "mid", low: "lo" }[band] || "";
  return el("span", { class: `fit ${tone}`.trim(), role: "img", "aria-label": label, title: label },
    ring, el("span", { class: "fit-n", "aria-hidden": "true", text: String(n) }));
}

function prio(score) {
  const n = score == null ? "none" : score >= 75 ? 3 : score >= 60 ? 2 : score >= 45 ? 1 : 0;
  const label = score == null ? "Not ranked yet" : `Rank score ${score}`;
  return el("span", { class: `prio p${n}`, role: "img", "aria-label": label, title: label }, el("i"), el("i"), el("i"));
}

function remotePill(label, cls) {
  const r = REMOTE[label];
  return r ? el("span", { class: cls || "pill", title: r[0] }, el("span", { class: `dot ${r[1]}`, "aria-hidden": "true" }), r[0]) : null;
}

async function decide(lead, decision) {
  if (!lead) return;
  if (lead.only_in_notion) {
    toast("This row is only in Notion, so set its Decision there.");
    return;
  }
  const before = visibleLeads();
  const index = before.findIndex((l) => l.key === lead.key);
  let result;
  try {
    result = await api("/api/leads/decision", { key: lead.key, decision });
  } catch (err) {
    toast(err.message, true);
    return;
  }
  lead.user_decision = decision;
  ui.last = lead.key;
  const after = visibleLeads();
  if (!after.some((l) => l.key === lead.key)) {
    const next = after[Math.min(Math.max(index, 0), after.length - 1)];
    ui.lead = next ? next.key : null;
  }
  ui.reveal = true;
  const name = lead.company || lead.title || "Lead";
  if (result.notion_error) {
    toast(`Saved on this computer. Notion didn't take it (${result.notion_error}); the next sync sends it.`, true);
  } else if (result.notion_pending) {
    toast(`Saved on this computer. ${name} isn't in Notion yet; the next sync adds it with your decision.`);
  } else {
    toast(decision === "shortlist" ? `Shortlisted ${name}. Press U to undo.`
      : decision === "skip" ? `Skipped ${name}. Press U to undo.` : `Moved ${name} back to its filter result.`);
  }
  render();
}

function undoLead() {
  const current = currentLead();
  const target = current && current.user_decision ? current : data.leads.find((l) => l.key === ui.last && l.user_decision);
  if (target) decide(target, null);
}

function leadRow(l) {
  const g = GROUP_INFO[leadBucket(l)];
  const role = l.role_type || l.employment_type;
  const pay = (l.pay_mine && payShort(l.pay_mine)) || leadPay(l, true);
  return row(ui.lead === l.key, () => { ui.lead = l.key; if (narrow.matches) ui.detail = true; render(); },
    prio(l.rank_score),
    st(g.kind, g.label),
    el("span", { class: "r-main" },
      el("span", { class: "r-title", text: l.title || "Untitled role" }),
      el("span", { class: "r-sub" }, el("span", { text: l.company || "" }),
        pay ? el("span", { class: "r-pay-m num", text: pay }) : null)),
    el("span", { class: "r-meta" },
      remotePill(l.remote_label),
      role ? el("span", { class: "pill opt", text: cap(role) }) : null),
    el("span", { class: "r-pay num", text: pay || "" }),
    fitMeter(l.fit_score, l.fit),
    el("span", { class: "r-date", text: shortDate(l.posted_date || l.first_seen) }));
}

function leadDetail(l) {
  if (!l) return el("aside", { class: "detail blank" }, "Select a lead to see its details.");
  const g = GROUP_INFO[leadBucket(l)];
  const role = l.role_type || l.employment_type;
  return el("aside", { class: "detail", "aria-label": "Lead details" },
    el("div", { class: "d-top" }, backButton("Leads"), l.company ? avatar(l.company) : null, el("span", { text: l.company || "" })),
    el("h2", { class: "d-title", text: l.title || "Untitled role" }),
    el("div", { class: "d-actions" },
      l.only_in_notion ? null : l.user_decision
        ? btn("Undo", "U", () => decide(l, null))
        : [btn("Shortlist", "S", () => decide(l, "shortlist"), "primary"), btn("Skip", "X", () => decide(l, "skip"))],
      postingButton(l.url), notionButton(l.notion_url)),
    l.only_in_notion ? el("p", { class: "muted", text: "This row is only in Notion, so set its Decision there." }) : null,
    props([
      ["Status", [st(g.kind, g.label), g.label]],
      ["Remote", remotePill(l.remote_label, "inline")],
      ["Location", l.location],
      ["Pay", leadPay(l) ? [leadPay(l), payMineText(l)].filter(Boolean).join(" · ") : "Not listed"],
      ["Role", role ? cap(role) : null],
      ["Skills match", typeof l.fit_score === "number"
        ? [fitMeter(l.fit_score, l.fit), l.fit_basis === "jd" ? "from the job description" : "from keywords"]
        : fitMeter(null, null, true)],
      ["Rank", l.rank_score != null ? [prio(l.rank_score), `${l.rank_score}${l.rank_verdict ? " · " + l.rank_verdict : ""}`] : "Not ranked yet"],
      ["Posted", longDate(l.posted_date)],
      ["First seen", longDate(l.first_seen)],
      ["Deadline", longDate(l.deadline)],
      ["Source", l.portal ? cap(l.portal) : null],
    ]),
    chips("Skills you have", l.fit_matched, "have"),
    chips("Skills it asks for that you don't list", l.fit_missing, "miss"),
    bullets("Filter notes", l.filter_reasons),
    bullets("Strengths", l.strengths),
    bullets("Gaps", l.gaps));
}

function renderLeads() {
  const view = leadView(ui.sub);
  if (!data.leads.length) {
    return [topbar(["Leads"], btn("Add a lead", "N", openAddLead)), el("div", { class: "body" },
      empty("pass", "No leads yet", "Run /scrape or the scheduled search, or add one you found yourself."))];
  }
  const list = visibleLeads();
  if (!list.some((l) => l.key === ui.lead)) ui.lead = list.length ? list[0].key : null;
  const current = list.find((l) => l.key === ui.lead) || null;
  const pane = list.length
    ? groupedList("Leads", list, leadBucket, LEAD_GROUPS, leadRow)
    : empty(view[2], ui.query || ui.fit !== "any" ? "No matches" : `Nothing in ${view[1].toLowerCase()}`,
      ui.query || ui.fit !== "any" ? "Try another word or fit, or clear the search." : null);
  const fitSelect = picker("Show leads by fit", FIT_FILTERS, ui.fit,
    (e) => { ui.fit = e.target.value; ui.reveal = true; render(); });
  const sortSelect = picker("Order leads by", SORTS, ui.sort,
    (e) => { ui.sort = e.target.value; ui.reveal = true; render(); });
  const counts = Object.fromEntries(LEAD_VIEWS.map(([key, , , buckets]) =>
    [key, data.leads.filter((l) => buckets.includes(leadBucket(l))).length]));
  return [
    topbar(["Leads", view[1]], fitSelect, sortSelect, searchBox("Search leads"),
      el("button", { type: "button", class: "btn display-btn", onclick: openDisplay, "aria-label": "Display options" },
        el("span", { class: "i i-filters", "aria-hidden": "true" }), "Display"),
      btn("Add a lead", "N", openAddLead, "primary")),
    tabs("Lead views", LEAD_VIEWS.map(([key, label]) => [`#leads/${key}`, label, key === ui.sub, counts[key]])),
    el("div", { class: `body split${ui.detail && current ? " show-detail" : ""}` },
      el("div", { class: "pane", id: "pane" }, pane), leadDetail(current)),
  ];
}

// ---------- applications ----------
const APP_GROUPS = [
  ["offer", "Offer", "good"],
  ["interview", "Interviewing", "progress"],
  ["applied", "Applied", "pass"],
  ["other", "Other", "all"],
  ["closed", "Closed", "skip"],
];

function appGroup(a) {
  const s = String(a.status || "").toLowerCase();
  if (s.startsWith("offer") || s === "accepted") return "offer";
  if (s.startsWith("interview")) return "interview";
  if (["applied", "sent", "submitted"].includes(s)) return "applied";
  if (["rejected", "withdrawn", "closed", "declined", "ghosted", "no_response"].includes(s)) return "closed";
  return "other";
}

const appKey = (a) => `${a.date}|${a.company}|${a.role}`;

function visibleApps() {
  const order = Object.fromEntries(APP_GROUPS.map(([k], i) => [k, i]));
  return data.applications
    .filter((a) => matchesQuery(`${a.role} ${a.company} ${a.status} ${a.channel}`))
    .sort((a, b) => order[appGroup(a)] - order[appGroup(b)] || String(b.date).localeCompare(String(a.date)));
}

function appRow(a) {
  const g = APP_GROUPS.find((x) => x[0] === appGroup(a));
  return row(ui.app === appKey(a), () => { ui.app = appKey(a); if (narrow.matches) ui.detail = true; render(); },
    st(g[2], cap(a.status) || g[1]),
    el("span", { class: "r-title", text: a.role || "Role" }),
    el("span", { class: "r-sub", text: a.company || "" }),
    el("span", { class: "r-fill" }),
    el("span", { class: "r-meta" },
      a.channel ? el("span", { class: "pill", text: cap(a.channel) }) : null,
      a.role_type ? el("span", { class: "pill opt", text: cap(a.role_type) }) : null,
      a.fit_rating ? el("span", { class: "pill opt num", text: `Fit ${a.fit_rating}` }) : null),
    el("span", { class: "r-date", text: shortDate(a.date) }));
}

function appDetail(a) {
  if (!a) return el("aside", { class: "detail blank" }, "Select an application to see its details.");
  const g = APP_GROUPS.find((x) => x[0] === appGroup(a));
  return el("aside", { class: "detail", "aria-label": "Application details" },
    el("div", { class: "d-top" }, backButton("Applications"), a.company ? avatar(a.company) : null, el("span", { text: a.company || "" })),
    el("h2", { class: "d-title", text: a.role || "Role" }),
    props([
      ["Status", [st(g[2], g[1]), cap(a.status) || g[1]]],
      ["Company", a.company],
      ["Sector", a.sector],
      ["Role", a.role_type ? cap(a.role_type) : null],
      ["Applied", longDate(a.date)],
      ["Channel", a.channel ? cap(a.channel) : null],
      ["Contact", a.contact_person],
      ["Fit", a.fit_rating],
      ["Deadline", longDate(a.deadline)],
      ["CV", a.cv_file],
      ["Cover letter", a.cover_letter_file],
      ["Source", a.source],
    ]),
    a.notes ? el("section", { class: "d-sec" }, el("h3", { text: "Notes" }), el("p", { text: a.notes })) : null,
    el("section", { class: "d-sec" }, el("h3", { text: "Read only" }),
      el("p", { class: "muted", text: "This comes from job_search_tracker.csv. /apply, /status and /outcome update it." })));
}

function renderApplications() {
  if (!data.applications.length) {
    return [topbar(["Applications"]), el("div", { class: "body" },
      empty("pass", "No applications yet", "They show up here once job_search_tracker.csv has rows."))];
  }
  const list = visibleApps();
  if (!list.some((a) => appKey(a) === ui.app)) ui.app = list.length ? appKey(list[0]) : null;
  const current = list.find((a) => appKey(a) === ui.app) || null;
  return [
    topbar(["Applications"], el("span", { class: "top-note", text: "Read only" }), searchBox("Search applications")),
    el("div", { class: `body split${ui.detail && current ? " show-detail" : ""}` },
      el("div", { class: "pane", id: "pane" }, list.length
        ? groupedList("Applications", list, appGroup, APP_GROUPS, appRow)
        : empty("all", "No matches", "Try another word, or clear the search.")),
      appDetail(current)),
  ];
}

// ---------- drafts ----------
const KIND_LABEL = { cv: "CV", cover_letter: "Cover letter", email: "Email" };
const KIND_ORDER = { cv: 0, cover_letter: 1, email: 2 };
const MARK = { approved: ["done", "Approved"], rejected: ["skip", "Rejected"] };

// "northwind-labs_ml-intern_founder" -> "Northwind Labs · ml intern · founder"
function groupName(group) {
  const [company, ...rest] = String(group || "").split("_");
  const title = company.split("-").filter(Boolean).map((w) => w[0].toUpperCase() + w.slice(1)).join(" ");
  return [title, ...rest.map((r) => r.replace(/-/g, " "))].filter(Boolean).join(" · ");
}

function markInfo(mark) {
  return MARK[mark] || ["pass", "Not marked"];
}

function orderedDrafts() {
  return data.drafts.slice().sort((a, b) => String(a.group).localeCompare(String(b.group)) ||
    (KIND_ORDER[a.kind] ?? 9) - (KIND_ORDER[b.kind] ?? 9) || String(a.name).localeCompare(String(b.name)));
}

function currentDraft() {
  return data && ui.view === "drafts" ? data.drafts.find((d) => d.path === ui.draft) || null : null;
}

async function markDraft(d, mark) {
  if (!d) return;
  try {
    await api("/api/drafts/mark", { path: d.path, mark });
  } catch (err) {
    toast(err.message, true);
    return;
  }
  d.mark = mark;
  toast(mark ? `Marked ${KIND_LABEL[d.kind] || "draft"} as ${mark}. Saved on this computer only.` : "Mark cleared.");
  render();
}

function draftRow(d) {
  const [kind, label] = markInfo(d.mark);
  return row(ui.draft === d.path, () => { ui.draft = d.path; if (narrow.matches) ui.detail = true; render(); },
    st(kind, label),
    el("span", { class: "r-title", text: KIND_LABEL[d.kind] || "Draft" }),
    el("span", { class: "r-fill" }),
    el("span", { class: "pill", text: String(d.format || "").toUpperCase() }),
    el("span", { class: "r-date", text: shortDate(d.modified) }));
}

function draftPreview(d) {
  const src = "/files/" + d.path.split("/").map(encodeURIComponent).join("/");
  const [kind, label] = markInfo(d.mark);
  let body;
  if (d.format === "pdf") {
    body = el("iframe", { src, title: d.name });
  } else {
    body = el("pre", { text: "Loading…" });
    fetch(src).then((r) => (r.ok ? r.text() : Promise.reject(new Error("Couldn't open the file."))))
      .then((t) => { body.textContent = t; })
      .catch((e) => { body.textContent = e.message; });
  }
  return el("section", { class: "preview", "aria-label": "Draft preview" },
    el("div", { class: "pv-head" }, backButton("Drafts"), st(kind, label),
      el("span", { class: "pv-name", text: d.name }), el("span", { class: "r-fill" }),
      el("span", { class: "faint", text: "Marks stay on this computer. Nothing is sent." })),
    el("div", { class: "pv-body" }, body));
}

function renderDrafts() {
  if (!data.drafts.length) {
    return [topbar(["Drafts"]), el("div", { class: "body" }, empty("pass", "No drafts yet",
      "Tailored CVs (cv/main_*), cover letters (cover_letters/cover_*) and email drafts (drafts/emails/) show up here."))];
  }
  const list = orderedDrafts();
  if (!list.some((d) => d.path === ui.draft)) ui.draft = (list.find((d) => d.format === "pdf") || list[0]).path;
  const current = list.find((d) => d.path === ui.draft);
  const groups = [...new Set(list.map((d) => d.group))].map((g) => [g, groupName(g), null]);
  return [
    topbar(["Drafts", groupName(current.group)],
      btn("Approve", "A", () => markDraft(current, current.mark === "approved" ? null : "approved"), null, current.mark === "approved"),
      btn("Reject", "R", () => markDraft(current, current.mark === "rejected" ? null : "rejected"), null, current.mark === "rejected")),
    el("div", { class: `body drafts${ui.detail ? " show-detail" : ""}` },
      el("div", { class: "pane narrow-list", id: "pane" }, groupedList("Drafts", list, (d) => d.group, groups, draftRow)),
      draftPreview(current)),
  ];
}

// ---------- filters ----------
// One entry per setting: [path, label, kind, hint]
const FILTER_FORM = [
  ["Where the job can be", [
    ["region.mode", "Search mode", "select",
      "In my countries: only roles in or limited to the countries below, such as India only. Open to me: those, plus remote roles open worldwide. Anywhere: no region check"],
    ["region.countries", "Your countries", "list", "India, Singapore"],
    ["region.allow_region_locked", "Keep remote roles locked to another region", "bool"],
    ["workplace.allow", "Workplace, anywhere", "checks",
      "A kind ticked here is fine wherever the job is. To take hybrid or on-site roles only in some places, leave them unticked and list the places below"],
    ["workplace.onsite_cities", "Cities where hybrid or on-site is fine too", "list", "Bengaluru, Pune"],
    ["workplace.onsite_countries", "Countries where hybrid or on-site is fine too", "list", "India"],
    ["workplace.city_countries", "More cities and their countries", "json"],
  ]],
  ["Time zone", [
    ["timezone.home_utc_offset", "Your UTC offset", "number", "5.5"],
    ["timezone.work_hours", "Your working hours", "numbers", "9, 17"],
    ["timezone.min_overlap_hours", "Minimum overlap in hours", "number"],
  ]],
  ["Pay", [
    ["pay.min_amount", "Minimum pay", "number", "Blank for no minimum"],
    ["pay.floors_by_country", "Minimum pay by country", "json"],
    ["pay.currency", "Currency", "text", "USD"],
    ["pay.period", "Per", "select"],
    ["pay.keep_unlisted", "Keep roles that list no pay", "bool"],
    ["pay.rates_to_usd", "Exchange rates to USD", "json"],
  ]],
  ["Role and company", [
    ["role.types", "Role types", "checks"],
    ["role.min_duration_months", "Shortest length in months", "number"],
    ["role.max_duration_months", "Longest length in months", "number"],
    ["company.yc_only", "Y Combinator companies only", "bool"],
    ["company.stages", "Company stages", "checks"],
  ]],
  ["Fit and freshness", [
    ["skills.keywords", "Skills to look for", "list", "python, react"],
    ["skills.min_matches", "Minimum skills matched", "number"],
    ["posting.max_age_days", "Newest postings only, in days", "number", "Blank for any age"],
    ["apply.methods", "How you can apply", "checks"],
    ["review_when_unknown", "Hold for review when a posting doesn't say", "checks"],
  ]],
];
const HINT_ONLY = new Set(["select", "bool", "checks", "json", "rows"]);

// pipeline_settings.json (PIPELINE.md). Portals are listed from the settings themselves.
function searchForm(config) {
  const portals = Object.keys(config.portals || {}).map((name) => {
    const linkedin = name === "linkedin-search";
    return [`portals.${name}.enabled`, `Run ${name}`, "bool",
      linkedin ? "LinkedIn's terms forbid automated access; keep it low-volume and personal" : null];
  });
  const searches = Object.keys(config.portals || {}).map((name) =>
    [`portals.${name}.searches`, `${name} searches`, "json", "A list with one object per search; each key is one of the portal's own options", null, []]);
  return [
    ["What to look for", [
      ["queries", "Search terms", "list", "intern, machine learning"],
      ["jobage_days", "Postings from the last how many days", "number"],
      ["limit_per_search", "Results kept per portal search", "number"],
      ["max_details_per_run", "Detail pages a run may open", "number"],
    ]],
    ["Sources", [["company_feeds.enabled", "Read the boards on your company watchlist", "bool"], ...portals, ...searches,
      ["_new_portal", "Add a portal", "text", "Its folder name under .agents/skills"]]],
    ["Fit", [
      ["fit_bands.high", "High fit from this skills match", "number", "70"],
      ["fit_bands.medium", "Medium fit from this skills match", "number", "40"],
    ]],
    ["Claude searching the web", [
      ["web_search.enabled", "Let Claude Code search the web each run", "bool",
        "Finds postings on company career pages and boards without a portal, with your search terms and filters. Uses your Claude sign-in and plan limits, once a run"],
      ["web_search.max_results", "Postings it may bring back", "number"],
      ["web_search.timeout_seconds", "Seconds the search may take", "number"],
    ]],
    ["Claude ranking each new job", [
      ["ranking.enabled", "Let Claude Code rank new jobs that pass your filters", "bool",
        "Scores each job the way /rank does, so Best match puts Claude's judgement first. One call per job, best skills match first, with your Claude sign-in and plan limits"],
      ["ranking.max_per_run", "Jobs ranked per run", "number"],
      ["ranking.min_fit_score", "Only jobs with a skills match of at least", "number"],
      ["ranking.timeout_seconds", "Seconds one ranking may take", "number"],
    ]],
    ["Claude reading each new posting", [
      ["reading.enabled", "Let Claude Code read new postings for their skills", "bool", "Uses your Claude sign-in, no API key"],
      ["reading.min_fit_score", "Only postings with a skills match of at least", "number"],
      ["reading.max_per_run", "Readings per run", "number"],
      ["reading.timeout_seconds", "Seconds one reading may take", "number"],
    ]],
    ["Notion", [
      ["notion.enabled", "Sync to your Notion database after each run", "bool", "Needs NOTION_TOKEN and setup (NOTION_STORE.md)"],
      ["notion.include_failed", "Also sync postings your filters failed", "bool"],
    ]],
  ];
}

const SKILLS_FORM = [
  ["Your skills", [
    ["skills", "Skills", "rows", "Aliases are your own spellings, separated by commas", [
      ["name", "Skill", "text"], ["level", "Level", "select", "skills.level", "working"], ["aliases", "Aliases", "list"]]],
  ]],
  ["How matches count", [
    ["weights.strong", "A skill you're strong in", "number"],
    ["weights.working", "A skill you work with", "number"],
    ["weights.learning", "A skill you're learning", "number"],
    ["weights.required", "A skill the posting requires", "number"],
    ["weights.nice_to_have", "A skill that's nice to have", "number"],
  ]],
];

const COMPANIES_FORM = [
  ["Companies to watch", [
    ["companies", "Companies", "rows", "The board name is the slug in the company's careers link; region matters only on Lever", [
      ["name", "Company", "text"], ["ats", "Board", "select", "companies.ats"], ["slug", "Board name", "text"],
      ["region", "Region", "select", "companies.region"]]],
  ]],
];

// Each settings page: where its data sits in the snapshot, how it saves, and what it says.
const SETTINGS = {
  filters: {
    title: "Filters", file: "job_filters.json", key: "filters", form: () => FILTER_FORM,
    lead: (v) => (v.file_exists ? "Your job_filters.json. Saving re-checks every stored lead. Nothing is deleted."
      : "No job_filters.json yet, so these are the neutral defaults. Saving creates the file."),
    save: async (config) => {
      const c = (await api("/api/filters", { filters: config })).rescreen || {};
      return c.pass === undefined ? "Filters saved." : `Filters saved. ${c.pass} pass, ${c.review} need a look, ${c.fail} filtered out.`;
    },
  },
  search: {
    title: "Search", file: "pipeline_settings.json", key: "pipeline", form: searchForm,
    lead: (v) => (v.file_exists ? "Your pipeline_settings.json, which every scheduled run reads. Only what differs from the defaults is saved."
      : "No pipeline_settings.json yet, so these are the defaults. Saving creates the file."),
    note: (v) => {
      const cmd = (step) => ((v.config[step] || {}).command || []).join(" ");
      return `Claude Code is started with: ${cmd("web_search")} to search, ${cmd("ranking")} to rank, and ${cmd("reading")} to read. Those change only by hand in the file.`;
    },
    save: async (config) => {
      const added = String(config._new_portal || "").trim();
      delete config._new_portal;
      if (added && !(config.portals || {})[added]) config.portals = { ...config.portals, [added]: { enabled: false } };
      // A portal that is off and has no searches yet stays without them, as the file allows.
      for (const cfg of Object.values(config.portals || {})) {
        if (cfg && !cfg.enabled && Array.isArray(cfg.searches) && !cfg.searches.length) delete cfg.searches;
      }
      await api("/api/settings/pipeline", { settings: config });
      return added ? `Search settings saved with ${added} added, switched off until you add its searches.`
        : "Search settings saved. The next run uses them.";
    },
  },
  skills: {
    title: "Skills", file: "fit_profile.json", key: "fit_profile", form: () => SKILLS_FORM,
    lead: (v) => (v.file_exists ? "Your fit_profile.json. Saving scores every stored lead again."
      : "No fit_profile.json yet. Add your skills and save to start scoring leads."),
    save: async (config) => {
      const c = (await api("/api/settings/fit-profile", { profile: config })).rescore || {};
      return c.changed === undefined ? "Skills saved." : `Skills saved. ${c.changed} lead${c.changed === 1 ? "" : "s"} scored again.`;
    },
  },
  companies: {
    title: "Companies", file: "job_watchlist.json", key: "watchlist", form: () => COMPANIES_FORM,
    lead: (v) => (v.file_exists ? "Your job_watchlist.json: the Greenhouse, Lever and Ashby boards the company feeds read."
      : "No job_watchlist.json yet. Add the companies whose job boards you want read."),
    save: async (config) => {
      const n = (await api("/api/settings/watchlist", { companies: config.companies })).companies;
      return `Watchlist saved with ${n} compan${n === 1 ? "y" : "ies"}.`;
    },
  },
};

function getPath(obj, path) {
  return path.split(".").reduce((o, k) => (o == null ? undefined : o[k]), obj);
}

function setPath(obj, path, value) {
  const keys = path.split(".");
  let o = obj;
  for (const k of keys.slice(0, -1)) o = o[k] = o[k] && typeof o[k] === "object" ? o[k] : {};
  o[keys[keys.length - 1]] = value;
}

// extra: the columns of a "rows" field, or the empty value of a "json" field ({} unless given).
function control(path, label, kind, hint, value, choices, markDirty, extra) {
  const id = "f-" + path.replace(/\./g, "-");
  if (kind === "bool") {
    return el("label", { class: "switch" },
      el("input", { type: "checkbox", id, "data-path": path, "data-kind": kind, checked: value ? true : null, "aria-label": label }),
      el("span", { class: "track", "aria-hidden": "true" }));
  }
  if (kind === "select") {
    return el("select", { id, "data-path": path, "data-kind": kind, "aria-label": label },
      (choices[path] || []).map((c) => el("option", { value: c, selected: c === value ? true : null, text: cap(c) })));
  }
  if (kind === "checks") {
    return el("div", { class: "toggles", "data-path": path, "data-kind": kind, role: "group", "aria-label": label },
      (choices[path] || []).map((c) => el("button", {
        type: "button", class: "tog", "data-value": c, "aria-pressed": (value || []).includes(c) ? "true" : "false",
        onclick: (e) => {
          const b = e.currentTarget;
          b.setAttribute("aria-pressed", b.getAttribute("aria-pressed") === "true" ? "false" : "true");
          markDirty();
        },
      }, cap(c))));
  }
  if (kind === "json") {
    const blank = extra === undefined || extra === null ? {} : extra;
    const t = el("textarea", { id, "data-path": path, "data-kind": kind, "data-empty": JSON.stringify(blank), spellcheck: "false", "aria-label": label });
    t.value = JSON.stringify(value == null ? blank : value, null, 2);
    return t;
  }
  if (kind === "rows") return rowsEditor(path, label, extra, value || [], choices, markDirty);
  let text = value;
  if (kind === "list" || kind === "numbers") text = (value || []).join(", ");
  return el("input", {
    type: kind === "number" ? "number" : "text", step: kind === "number" ? "any" : null, id,
    "data-path": path, "data-kind": kind, placeholder: hint || null, "aria-label": label,
    value: text == null ? "" : String(text),
  });
}

// A list of objects edited as rows. Columns are [field, label, "text" | "list" | "select", choicesKey, default].
function rowsEditor(path, label, columns, items, choices, markDirty) {
  const body = el("div", { class: "rows-body" });
  const addRow = (item) => {
    const line = el("div", { class: "rows-line", role: "group", "aria-label": label },
      columns.map(([field, colLabel, type, key, fallback]) => {
        const value = item[field] ?? fallback;
        if (type === "select") {
          return el("select", { "data-field": field, "data-type": type, "aria-label": colLabel },
            (choices[key] || []).map((c) => el("option", { value: c, selected: c === value ? true : null, text: cap(c) })));
        }
        return el("input", {
          type: "text", "data-field": field, "data-type": type, "aria-label": colLabel, placeholder: colLabel,
          value: type === "list" ? (value || []).join(", ") : value == null ? "" : String(value),
        });
      }),
      el("button", {
        type: "button", class: "btn ghost", "aria-label": `Remove this ${singular(label)}`,
        onclick: () => { line.remove(); markDirty(); },
      }, "Remove"));
    body.append(line);
  };
  items.forEach(addRow);
  return el("div", { class: "rows-ed", id: "f-" + path.replace(/\./g, "-"), "data-path": path, "data-kind": "rows" },
    el("div", { class: "rows-head", "aria-hidden": "true" }, columns.map(([, colLabel]) => el("span", { text: colLabel })), el("span")),
    body,
    el("button", { type: "button", class: "btn", onclick: () => { addRow({}); markDirty(); } }, `Add ${singular(label)}`));
}

function singular(label) {
  return label.toLowerCase().replace(/ies$/, "y").replace(/s$/, "");
}

function readRows(node) {
  // A row with nothing typed in it is left out; a choice in a list alone doesn't count as typing.
  const lines = [...node.querySelectorAll(".rows-line")]
    .filter((line) => [...line.querySelectorAll("input[data-field]")].some((input) => input.value.trim()));
  return lines.map((line) => {
    const item = {};
    for (const input of line.querySelectorAll("[data-field]")) {
      const raw = input.value.trim();
      item[input.dataset.field] = input.dataset.type === "list" ? raw.split(",").map((t) => t.trim()).filter(Boolean) : raw;
    }
    return item;
  });
}

function readForm(form, base) {
  const config = JSON.parse(JSON.stringify(base));
  delete config._comment;
  for (const node of form.querySelectorAll("[data-path]")) {
    const path = node.dataset.path;
    const kind = node.dataset.kind;
    let value;
    if (kind === "bool") value = node.checked;
    else if (kind === "checks") value = [...node.querySelectorAll('[aria-pressed="true"]')].map((b) => b.dataset.value);
    else if (kind === "rows") value = readRows(node);
    else if (kind === "list") value = node.value.split(",").map((s) => s.trim()).filter(Boolean);
    else if (kind === "numbers") value = node.value.split(",").map((s) => s.trim()).filter(Boolean).map(Number);
    else if (kind === "number") value = node.value.trim() === "" ? null : Number(node.value);
    else if (kind === "json") {
      try { value = JSON.parse(node.value.trim() || node.dataset.empty || "{}"); } catch (_) {
        throw new Error(`${node.getAttribute("aria-label")} must be valid JSON.`);
      }
    } else value = node.value.trim();
    setPath(config, path, value);
  }
  return config;
}

function renderSettings(name) {
  const page = SETTINGS[name];
  const view = data[page.key];
  const state = el("span", { class: "state", role: "status", text: view.file_exists ? "All changes saved" : "Using the defaults" });
  const markDirty = () => { ui.dirty = true; state.className = "state dirty"; state.textContent = "Unsaved changes"; };
  const save = el("button", { type: "submit", class: "btn primary", form: "settings-form", disabled: view.broken ? true : null },
    "Save changes", kbd(`${MOD} ↵`));
  const choices = view.choices || {};
  const form = el("form", { id: "settings-form", class: "settings", novalidate: true, oninput: markDirty, onchange: markDirty },
    el("h1", { text: page.title }),
    el("p", { class: "lead", text: page.lead(view) }),
    view.error ? el("p", { class: "error", text: view.broken
      ? `Your ${page.file} can't be read, so saving is off until you fix or delete it by hand: ${view.error}`
      : `Your ${page.file} has a problem to fix here before it can be saved: ${view.error}` }) : null,
    page.note ? el("p", { class: "muted", text: page.note(view) }) : null,
    page.form(view.config).map(([title, fields]) => el("section", { class: "s-sec" }, el("h2", { text: title }),
      el("div", { class: "card" }, fields.map(([path, label, kind, hint, columns, empty]) =>
        el("div", { class: kind === "json" || kind === "rows" ? "s-row stack" : "s-row" },
          el("div", {}, el("label", { class: "s-label", for: kind === "checks" ? null : "f-" + path.replace(/\./g, "-"), text: label }),
            HINT_ONLY.has(kind) && hint ? el("div", { class: "s-hint", text: hint }) : null),
          control(path, label, kind, hint, getPath(view.config, path), choices, markDirty, kind === "rows" ? columns : empty)))))));
  form.addEventListener("keydown", (e) => {
    if ((e.metaKey || e.ctrlKey) && e.key === "Enter") { e.preventDefault(); form.requestSubmit(); }
  });
  form.addEventListener("submit", async (e) => {
    e.preventDefault();
    state.className = "state";
    state.textContent = "Saving…";
    save.disabled = true;
    try {
      const message = await page.save(readForm(form, view.config));
      ui.dirty = false;
      data = await api("/api/state");
      toast(message);
      render();
    } catch (err) {
      state.className = "state bad";
      state.textContent = err.message;
      save.disabled = false;
    }
  });
  return [
    topbar(["Settings", page.title], el("span", { class: "top-note", text: page.file })),
    tabs("Settings pages", SETTINGS_NAV.map(([view, label]) => [`#${view}`, label, view === name])),
    el("div", { class: "body settings-body" },
      el("div", { class: "scroll", id: "pane" }, form),
      el("div", { class: "savebar" }, state, save)),
  ];
}

// ---------- sidebar ----------
const NAV = [
  ["leads", "Leads", "leads", "1"],
  ["applications", "Applications", "apps", "2"],
  ["drafts", "Drafts", "drafts", "3"],
];
const SETTINGS_NAV = [
  ["filters", "Filters", "filters", "4"],
  ["search", "Search", "search", "5"],
  ["skills", "Skills", "filters", "6"],
  ["companies", "Companies", "apps", "7"],
];

function renderSide() {
  const counts = data ? { leads: data.leads.length, applications: data.applications.length, drafts: data.drafts.length } : {};
  const leadCount = (buckets) => (data ? data.leads.filter((l) => buckets.includes(leadBucket(l))).length : "");
  side.replaceChildren(
    el("div", { class: "ws" }, el("span", { class: "ws-mark", "aria-hidden": "true", text: "J" }), el("span", { text: "Job search" })),
    el("button", { type: "button", class: "jump", onclick: openPalette }, icon("search"), el("span", { text: "Jump to…" }), kbd(`${MOD} K`)),
    el("nav", { class: "nav", "aria-label": "Sections" },
      NAV.map(([view, label, ic]) => el("a", {
        class: "nav-item", href: "#" + view,
        "aria-current": ui.view === view && view !== "leads" ? "page" : null,
      }, icon(ic), el("span", { text: label }), counts[view] != null ? el("span", { class: "count", text: String(counts[view]) }) : null)),
      el("div", { class: "nav-label", text: "Lead views" }),
      LEAD_VIEWS.map(([key, label, kind, buckets]) => el("a", {
        class: "nav-item sub", href: `#leads/${key}`,
        "aria-current": ui.view === "leads" && ui.sub === key ? "page" : null,
      }, st(kind, label), el("span", { text: label }), el("span", { class: "count", text: String(leadCount(buckets)) }))),
      el("div", { class: "nav-label", text: "Settings" }),
      SETTINGS_NAV.map(([view, label, ic]) => el("a", {
        class: "nav-item", href: "#" + view, "aria-current": ui.view === view ? "page" : null,
      }, icon(ic), el("span", { text: label })))),
    // On a phone the sidebar's lists give way to this bar along the bottom of the screen.
    el("nav", { class: "tabbar", "aria-label": "Sections" },
      [...NAV, ["filters", "Settings", "filters"]].map(([view, label, ic]) => el("a", {
        class: "tabbar-item", href: "#" + view,
        "aria-current": (view === "filters" ? SETTINGS_VIEWS.has(ui.view) : ui.view === view) ? "page" : null,
      }, icon(ic), el("span", { text: label })))),
    el("div", { class: "side-foot" },
      sourceNote(),
      el("button", { type: "button", class: "linkish", onclick: openHelp }, "Keyboard shortcuts", kbd("?"))));
}

function sourceNote() {
  const source = data && data.source;
  if (!source || source.kind !== "notion") return el("p", { text: "Runs on this computer. Nothing is sent." });
  if (source.error) {
    return el("p", { class: "warn-text", title: source.error, text: "Notion is out of reach, so this is the copy on this computer." });
  }
  return el("p", { text: "Jobs from your Notion database. Nothing is sent anywhere else." });
}

// ---------- command menu and help ----------
function commands() {
  const list = [];
  for (const [view, label, , key] of [...NAV, ...SETTINGS_NAV]) {
    list.push({ group: "Go to", label, key, run: () => { location.hash = view; } });
  }
  for (const [key, label] of LEAD_VIEWS) {
    list.push({ group: "Lead views", label: `Leads: ${label}`, run: () => { location.hash = `leads/${key}`; } });
  }
  const lead = currentLead();
  if (lead) {
    const name = lead.title || "lead";
    if (lead.user_decision) list.push({ group: "Selected lead", label: `Undo the decision on ${name}`, key: "U", run: () => decide(lead, null) });
    else {
      list.push({ group: "Selected lead", label: `Shortlist ${name}`, key: "S", run: () => decide(lead, "shortlist") });
      list.push({ group: "Selected lead", label: `Skip ${name}`, key: "X", run: () => decide(lead, "skip") });
    }
    if (safeUrl(lead.url)) list.push({ group: "Selected lead", label: "Open the posting", key: "O", run: () => openPosting(lead) });
  }
  const draft = currentDraft();
  if (draft) {
    list.push({ group: "Selected draft", label: "Mark as approved", key: "A", run: () => markDraft(draft, "approved") });
    list.push({ group: "Selected draft", label: "Mark as rejected", key: "R", run: () => markDraft(draft, "rejected") });
    if (draft.mark) list.push({ group: "Selected draft", label: "Clear the mark", run: () => markDraft(draft, null) });
  }
  list.push({ group: "Leads", label: "Add a lead", key: "N", run: openAddLead });
  list.push({ group: "Help", label: "Keyboard shortcuts", key: "?", run: openHelp });
  list.push({ group: "Help", label: "Reload your files", run: () => load(true) });
  return list;
}

function closeOverlay() {
  ui.overlay = null;
  layer.replaceChildren();
}

// kind "rise": on a phone the box rises from the bottom of the screen, within reach of a thumb.
function scrim(child, kind) {
  return el("div", { class: kind ? `scrim ${kind}` : "scrim", onmousedown: (e) => { if (e.target === e.currentTarget) closeOverlay(); } },
    child);
}

// On a phone the fit and order menus move out of the top bar into this sheet.
function openDisplay() {
  ui.overlay = "display";
  const choose = (title, options, field) => el("section", { class: "sh-sec" }, el("h3", { text: title }),
    el("div", { class: "sh-opts", role: "radiogroup", "aria-label": title }, options.map(([value, label]) => el("button", {
      type: "button", class: "sh-opt", role: "radio", "aria-checked": ui[field] === value ? "true" : "false",
      onclick: () => { ui[field] = value; ui.reveal = true; render(); openDisplay(); },
    }, el("span", { text: label }), el("span", { class: "sh-check", "aria-hidden": "true" })))));
  const box = el("div", { class: "sheet", role: "dialog", "aria-modal": "true", "aria-label": "Display options", tabindex: "-1" },
    el("div", { class: "sh-grab", "aria-hidden": "true" }),
    el("div", { class: "sh-head" }, el("h2", { text: "Display" }), btn("Done", null, closeOverlay, "ghost")),
    choose("Show", FIT_FILTERS, "fit"), choose("Order by", SORTS, "sort"));
  layer.replaceChildren(scrim(box, "rise"));
  box.focus();
}

function openPalette() {
  ui.overlay = "palette";
  ui.pq = "";
  ui.pi = 0;
  const listBox = el("div", { class: "p-list", role: "listbox", id: "p-list" });
  const filtered = () => {
    const q = ui.pq.trim().toLowerCase();
    return commands().filter((c) => !q || `${c.group} ${c.label}`.toLowerCase().includes(q));
  };
  const run = (c) => { closeOverlay(); c.run(); };
  const draw = () => {
    const items = filtered();
    ui.pi = Math.max(0, Math.min(ui.pi, items.length - 1));
    let group = null;
    const nodes = [];
    items.forEach((c, i) => {
      if (c.group !== group) { group = c.group; nodes.push(el("div", { class: "p-group", text: group })); }
      nodes.push(el("div", {
        class: "cmd", role: "option", "aria-selected": i === ui.pi ? "true" : "false",
        onmousemove: () => { if (ui.pi !== i) { ui.pi = i; draw(); } },
        onclick: () => run(c),
      }, el("span", { text: c.label }), c.key ? kbd(c.key) : null));
    });
    listBox.replaceChildren(...(nodes.length ? nodes : [el("div", { class: "p-empty", text: "No matching commands." })]));
    const sel = listBox.querySelector('[aria-selected="true"]');
    if (sel) sel.scrollIntoView({ block: "nearest" });
  };
  const input = el("input", {
    class: "p-input", placeholder: "Type a command or search…", "aria-label": "Command",
    autocomplete: "off", spellcheck: "false",
    oninput: (e) => { ui.pq = e.target.value; ui.pi = 0; draw(); },
    onkeydown: (e) => {
      if (e.key === "ArrowDown" || e.key === "ArrowUp") {
        e.preventDefault();
        ui.pi += e.key === "ArrowDown" ? 1 : -1;
        draw();
      } else if (e.key === "Enter") {
        e.preventDefault();
        const c = filtered()[ui.pi];
        if (c) run(c);
      }
    },
  });
  layer.replaceChildren(scrim(el("div", { class: "palette", role: "dialog", "aria-modal": "true", "aria-label": "Command menu" }, input, listBox)));
  draw();
  input.focus();
}

// A posting found by hand, such as a post on X: stored through the same filters and fit score as a run.
function openAddLead() {
  ui.overlay = "add";
  const field = (name, label, attrs) => el("label", { class: "a-field" }, el("span", { text: label }),
    el(attrs && attrs.rows ? "textarea" : "input", { name, ...(attrs && attrs.rows ? {} : { type: "text" }), ...attrs }));
  const status = el("p", { class: "a-status", role: "status" });
  const submit = el("button", { type: "submit", class: "btn primary" }, "Add lead");
  const form = el("form", { class: "add", role: "dialog", "aria-modal": "true", "aria-label": "Add a lead", novalidate: true },
    el("h2", { text: "Add a lead" }),
    el("p", { class: "muted", text: "Paste a post or posting you found. It goes through your filters and skills match like any other lead; nothing is sent anywhere." }),
    field("url", "Link to the post or posting", { required: true, placeholder: "https://", inputmode: "url" }),
    field("title", "Role", { required: true, placeholder: "ML intern" }),
    field("company", "Company", { required: true }),
    field("location", "Where", { placeholder: "Remote, or a city and country" }),
    field("salary", "Pay, as it's written", { placeholder: "INR 60,000 a month" }),
    field("description", "The post's text", { rows: 6, placeholder: "Paste it here, so the filters and skills match can read it" }),
    status,
    el("div", { class: "a-actions" }, el("button", { type: "button", class: "btn ghost", onclick: closeOverlay }, "Cancel"),
      submit));
  form.addEventListener("submit", async (e) => {
    e.preventDefault();
    const lead = {};
    for (const node of form.querySelectorAll("[name]")) lead[node.name] = node.value.trim();
    if (!lead.url || !lead.title || !lead.company) { status.textContent = "Add the link, the role and the company."; return; }
    status.textContent = "Adding…";
    submit.disabled = true;
    try {
      const result = await api("/api/leads/add", { lead });
      if (!result.added) { status.textContent = `Not added: ${result.reason}.`; return; }
      closeOverlay();
      data = await api("/api/state");
      // Show it: all leads, with no search or fit filter hiding it.
      ui.lead = result.added;
      ui.query = "";
      ui.fit = "any";
      ui.reveal = true;
      const verdict = { pass: "it passes your filters", review: "it needs a look", fail: "your filters fail it" }[result.verdict];
      toast(verdict ? `Added ${lead.title}: ${verdict}.` : `Added ${lead.title}.`);
      if (location.hash === "#leads/all") route();
      else location.hash = "leads/all";  // route() asks first if a settings page has unsaved changes
    } catch (err) {
      status.textContent = err.message;
    } finally {
      submit.disabled = false;
    }
  });
  layer.replaceChildren(scrim(form, "rise"));
  form.querySelector('[name="url"]').focus();
}

function openHelp() {
  ui.overlay = "help";
  const keys = [
    ["Open the command menu", [MOD, "K"]],
    ["Go to Leads, Applications, Drafts", ["1", "2", "3"]],
    ["Go to Filters, Search, Skills, Companies", ["4", "5", "6", "7"]],
    ["Move through the list", ["J", "K"]],
    ["Open details", ["↵"]],
    ["Shortlist, skip or undo a lead", ["S", "X", "U"]],
    ["Add a lead", ["N"]],
    ["Open the posting", ["O"]],
    ["Approve or reject a draft", ["A", "R"]],
    ["Search", ["/"]],
    ["Save settings", [MOD, "↵"]],
    ["Close or go back", ["Esc"]],
  ];
  const box = el("div", { class: "help", role: "dialog", "aria-modal": "true", "aria-label": "Keyboard shortcuts", tabindex: "-1" },
    el("h2", { text: "Keyboard shortcuts" }),
    el("dl", {}, keys.map(([what, ks]) => [el("dt", { text: what }), el("dd", {}, ks.map(kbd))])));
  layer.replaceChildren(scrim(box));
  box.focus();
}

// ---------- keyboard ----------
function openPosting(lead) {
  const href = lead && safeUrl(lead.url);
  if (href) window.open(href, "_blank", "noopener,noreferrer");
}

function move(delta) {
  if (!data) return;
  if (ui.view === "leads") step(visibleLeads(), "lead", (l) => l.key, delta);
  else if (ui.view === "applications") step(visibleApps(), "app", appKey, delta);
  else if (ui.view === "drafts") step(orderedDrafts(), "draft", (d) => d.path, delta);
}

document.addEventListener("keydown", (e) => {
  if ((e.metaKey || e.ctrlKey) && !e.altKey && e.key.toLowerCase() === "k") {
    e.preventDefault();
    if (ui.overlay === "palette") closeOverlay(); else openPalette();
    return;
  }
  if (ui.overlay) {
    if (e.key === "Escape") { e.preventDefault(); closeOverlay(); }
    return;
  }
  if (e.metaKey || e.ctrlKey || e.altKey || !data) return;
  const t = e.target;
  if (t && t.closest && t.closest("input, textarea, select, [contenteditable]")) return;
  const onPage = t === document.body || t === document.documentElement || (t.classList && t.classList.contains("row"));
  const key = e.key.length === 1 ? e.key.toLowerCase() : e.key;
  const go = { 1: "leads", 2: "applications", 3: "drafts", 4: "filters", 5: "search", 6: "skills", 7: "companies" }[key];
  if (go) { location.hash = go; return; }
  if (key === "?") { e.preventDefault(); openHelp(); return; }
  if (key === "/") {
    const s = document.getElementById("search");
    if (s) { e.preventDefault(); s.focus(); s.select(); }
    return;
  }
  if (key === "Escape") {
    if (ui.detail) { ui.detail = false; render(); }
    return;
  }
  if (SETTINGS_VIEWS.has(ui.view)) return;
  if (key === "j" || key === "ArrowDown" || key === "k" || key === "ArrowUp") {
    e.preventDefault();
    move(key === "j" || key === "ArrowDown" ? 1 : -1);
    render();
    return;
  }
  if (key === "Enter" && onPage) { ui.detail = true; render(); return; }
  if (ui.view === "leads") {
    const lead = currentLead();
    if (key === "s" && lead) decide(lead, "shortlist");
    else if (key === "x" && lead) decide(lead, "skip");
    else if (key === "u") undoLead();
    else if (key === "n") { e.preventDefault(); openAddLead(); }
    else if (key === "o") openPosting(lead);
  } else if (ui.view === "drafts") {
    const d = currentDraft();
    if (key === "a") markDraft(d, "approved");
    else if (key === "r") markDraft(d, "rejected");
  }
});

// ---------- shell ----------
function render() {
  renderSide();
  if (!data) return;
  const active = document.activeElement;
  const searchFocused = active && active.id === "search";
  const caret = searchFocused ? active.selectionStart : null;
  const old = document.getElementById("pane");
  const scroll = old ? old.scrollTop : 0;
  const here = `${ui.view}/${ui.sub}`;
  const sameView = main.dataset.view === here;

  const views = { leads: renderLeads, applications: renderApplications, drafts: renderDrafts };
  main.replaceChildren(...(SETTINGS_VIEWS.has(ui.view) ? renderSettings(ui.view) : views[ui.view]()));
  main.dataset.view = here;

  const pane = document.getElementById("pane");
  if (pane && sameView) pane.scrollTop = scroll;
  if (ui.reveal) {
    const sel = main.querySelector('.row[aria-selected="true"]');
    if (sel) sel.scrollIntoView({ block: "nearest" });
    ui.reveal = false;
  }
  if (searchFocused) {
    const s = document.getElementById("search");
    if (s) {
      s.focus();
      if (caret != null) s.setSelectionRange(caret, caret);
    }
  }
}

let routed = "";
function route() {
  const [view, sub] = location.hash.replace(/^#/, "").split("/");
  const next = VIEWS.includes(view) ? view : "leads";
  if (ui.dirty && next !== ui.view) {
    if (!window.confirm("Leave without saving your changes?")) {
      history.replaceState(null, "", routed || "#" + ui.view);
      return;
    }
    ui.dirty = false;
  }
  routed = location.hash;
  if (next !== ui.view) ui.query = "";
  ui.view = next;
  if (next === "leads" && LEAD_VIEWS.some((v) => v[0] === sub)) ui.sub = sub;
  ui.detail = false;
  closeOverlay();
  render();
}

window.addEventListener("hashchange", route);
// Installable as an app (127.0.0.1 counts as secure; a phone needs HTTPS, see DASHBOARD.md).
if (navigator.serviceWorker) navigator.serviceWorker.register("/sw.js").catch(() => {});
window.addEventListener("beforeunload", (e) => { if (ui.dirty) e.preventDefault(); });
window.addEventListener("focus", () => { if (!SETTINGS_VIEWS.has(ui.view) && !ui.overlay) load(); });
route();
load();
