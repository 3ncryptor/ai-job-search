// Job search dashboard. Plain DOM, no framework, no HTML strings: every value
// from your files is set with textContent, so a job description can never
// run code here. Every write is a POST to this local server, which only
// changes files on this computer.
"use strict";

const TOKEN = document.querySelector('meta[name="dashboard-token"]').content;
const main = document.getElementById("main");
const page = document.getElementById("page");
const ui = { view: "leads", leadFilter: "open", query: "", openLead: null, draft: null };
let data = null;

// ---------- tiny helpers ----------
function el(tag, attrs, ...children) {
  const node = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs || {})) {
    if (v === undefined || v === null || v === false) continue;
    if (k === "class") node.className = v;
    else if (k === "text") node.textContent = v;
    else if (k.startsWith("on")) node.addEventListener(k.slice(2), v);
    else node.setAttribute(k, v === true ? "" : String(v));
  }
  for (const child of children.flat()) {
    if (child === null || child === undefined || child === false) continue;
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

function extLink(value, text) {
  const href = safeUrl(value);
  return href ? el("a", { href, target: "_blank", rel: "noopener noreferrer", text }) : null;
}

function meta(...parts) {
  return el("div", { class: "meta" }, parts.filter(Boolean).map((p) => el("span", { text: p })));
}

function humanize(value) {
  return String(value || "").replace(/_/g, " ");
}

async function api(path, body) {
  const opts = body === undefined ? {} : {
    method: "POST",
    headers: { "Content-Type": "application/json", "X-Dashboard-Token": TOKEN },
    body: JSON.stringify(body),
  };
  const res = await fetch(path, opts);
  const json = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(json.error || `request failed (${res.status})`);
  return json;
}

async function load() {
  try {
    data = await api("/api/state");
  } catch (err) {
    main.replaceChildren(el("p", { class: "error", text: `Couldn't read your files: ${err.message}` }));
    return;
  }
  render();
}

// ---------- leads ----------
const LEAD_FILTERS = [
  ["open", "Open"],
  ["shortlist", "Shortlisted"],
  ["review", "Needs a look"],
  ["fail", "Filtered out"],
  ["skip", "Skipped"],
  ["all", "All"],
];

function leadBucket(lead) {
  if (lead.user_decision === "skip") return "skip";
  if (lead.user_decision === "shortlist") return "shortlist";
  if (lead.filter_verdict === "fail") return "fail";
  if (lead.filter_verdict === "review") return "review";
  return "open";
}

function leadMatches(lead, f) {
  const bucket = leadBucket(lead);
  if (f === "all") return true;
  if (f === "open") return bucket === "open" || bucket === "review" || bucket === "shortlist";
  return bucket === f;
}

function payText(pay) {
  if (!pay || (pay.min == null && pay.max == null)) return null;
  const fmt = (n) => Number(n).toLocaleString();
  const range = pay.max != null && pay.max !== pay.min ? `${fmt(pay.min)}–${fmt(pay.max)}` : fmt(pay.min ?? pay.max);
  return `${pay.currency || ""} ${range}${pay.period ? " / " + pay.period : ""}`.trim();
}

function sortLeads(list) {
  const rank = { shortlist: 0, open: 1, review: 2, fail: 3, skip: 4 };
  return list.slice().sort((a, b) =>
    rank[leadBucket(a)] - rank[leadBucket(b)] ||
    (Number(b.rank_score) || 0) - (Number(a.rank_score) || 0) ||
    String(b.first_seen || "").localeCompare(String(a.first_seen || "")));
}

async function decide(lead, decision) {
  try {
    await api("/api/leads/decision", { key: lead.key, decision });
    lead.user_decision = decision;
    render();
  } catch (err) {
    alert(err.message);
  }
}

function leadItem(lead) {
  const open = ui.openLead === lead.key;
  const verdict = lead.filter_verdict || "";
  const title = extLink(lead.url, lead.title || "Untitled role") || el("span", { text: lead.title || "Untitled role" });
  const tags = [];
  if (lead.user_decision === "shortlist") tags.push(el("span", { class: "tag good", text: "Shortlisted" }));
  if (lead.user_decision === "skip") tags.push(el("span", { class: "tag", text: "Skipped" }));
  if (verdict === "review") tags.push(el("span", { class: "tag warn", text: "Needs a look" }));

  const actions = el("div", { class: "actions" },
    lead.user_decision
      ? el("button", { type: "button", text: "Undo", onclick: () => decide(lead, null) })
      : [
          el("button", { type: "button", text: "Shortlist", onclick: () => decide(lead, "shortlist") }),
          el("button", { type: "button", text: "Skip", onclick: () => decide(lead, "skip") }),
        ],
    el("button", {
      type: "button", "aria-expanded": open ? "true" : "false", text: open ? "Less" : "Details",
      onclick: () => { ui.openLead = open ? null : lead.key; render(); },
    }));

  const details = open ? el("ul", { class: "details" },
    (lead.filter_reasons || []).map((r) => el("li", { text: r })),
    (lead.strengths || []).slice(0, 4).map((s) => el("li", { text: `Strength: ${s}` })),
    (lead.gaps || []).slice(0, 4).map((g) => el("li", { text: `Gap: ${g}` })),
    lead.deadline ? el("li", { text: `Deadline: ${lead.deadline}` }) : null,
    lead.first_seen ? el("li", { text: `First seen: ${lead.first_seen}` }) : null,
  ) : null;

  return el("li", { class: "item" },
    el("div", { class: "row" },
      el("div", { class: "title" }, el("span", { class: `dot ${verdict}`, "aria-hidden": "true" }), title),
      lead.rank_score != null ? el("span", { class: "score", text: String(lead.rank_score) }) : null),
    meta(lead.company, humanize(lead.remote_label === "unknown" ? "remote unclear" : lead.remote_label),
      lead.location, payText(lead.pay), humanize(lead.role_type || lead.employment_type),
      lead.posted_date ? `posted ${lead.posted_date}` : null),
    tags.length ? el("div", { class: "note" }, tags.reduce((acc, t, i) => (i ? acc.concat(" · ", t) : [t]), [])) : null,
    actions, details);
}

function renderLeads() {
  const leads = data.leads;
  if (!leads.length) {
    return el("p", { class: "empty", text: "No leads yet. Run /scrape in Claude Code and they'll show up here." });
  }
  const counts = Object.fromEntries(LEAD_FILTERS.map(([k]) => [k, leads.filter((l) => leadMatches(l, k)).length]));
  const q = ui.query.trim().toLowerCase();
  const shown = sortLeads(leads.filter((l) => leadMatches(l, ui.leadFilter) &&
    (!q || `${l.title} ${l.company} ${l.location}`.toLowerCase().includes(q))));

  const chips = el("div", { class: "chips", role: "group", "aria-label": "Show" },
    LEAD_FILTERS.map(([key, label]) => el("button", {
      type: "button", "aria-pressed": ui.leadFilter === key ? "true" : "false",
      onclick: () => { ui.leadFilter = key; render(); },
    }, label, el("span", { class: "count", text: String(counts[key]) }))));
  const search = el("input", {
    type: "search", placeholder: "Search", value: ui.query, "aria-label": "Search leads",
    oninput: (e) => { ui.query = e.target.value; renderKeepingFocus(); },
  });
  search.id = "lead-search";

  return el("section", {},
    el("div", { class: "bar" }, chips, search),
    shown.length ? el("ul", { class: "list" }, shown.map(leadItem)) : el("p", { class: "empty", text: "Nothing here." }));
}

// ---------- applications ----------
function renderApplications() {
  const apps = data.applications;
  if (!apps.length) {
    return el("p", { class: "empty", text: "No applications in job_search_tracker.csv yet." });
  }
  const sorted = apps.slice().sort((a, b) => String(b.date).localeCompare(String(a.date)));
  return el("section", {},
    el("p", { class: "summary", text: "From job_search_tracker.csv. Read only here; /apply and /status update it." }),
    el("ul", { class: "list" }, sorted.map((a) => el("li", { class: "item" },
      el("div", { class: "row" },
        el("div", { class: "title", text: `${a.role || "Role"} · ${a.company || "Company"}` }),
        el("span", { class: "score", text: humanize(a.status) })),
      meta(a.date, humanize(a.role_type), a.channel, a.fit_rating ? `fit ${a.fit_rating}` : null,
        a.deadline ? `deadline ${a.deadline}` : null),
      a.notes ? el("p", { class: "note", text: a.notes }) : null))));
}

// ---------- drafts ----------
const KIND_LABEL = { cv: "CV", cover_letter: "Cover letter", email: "Email" };

async function markDraft(d, mark) {
  try {
    await api("/api/drafts/mark", { path: d.path, mark });
    d.mark = mark;
    render();
  } catch (err) {
    alert(err.message);
  }
}

function draftPreview(d) {
  const src = "/files/" + d.path.split("/").map(encodeURIComponent).join("/");
  const head = el("div", {},
    el("div", { class: "row" },
      el("div", { class: "title", text: d.name }),
      el("span", { class: "score", text: d.mark ? humanize(d.mark) : "not marked" })),
    meta(KIND_LABEL[d.kind], d.format.toUpperCase(), `updated ${d.modified}`),
    el("div", { class: "actions" },
      el("button", { type: "button", "aria-pressed": d.mark === "approved" ? "true" : "false", text: "Approve", onclick: () => markDraft(d, "approved") }),
      el("button", { type: "button", "aria-pressed": d.mark === "rejected" ? "true" : "false", text: "Reject", onclick: () => markDraft(d, "rejected") }),
      d.mark ? el("button", { type: "button", text: "Clear", onclick: () => markDraft(d, null) }) : null),
    el("p", { class: "note faint", text: "Marks are saved on this computer only. Nothing is sent." }));

  if (d.format === "pdf") {
    return el("div", { class: "preview" }, head, el("iframe", { src, title: d.name, style: null }));
  }
  const pre = el("pre", { text: "Loading…" });
  fetch(src).then((r) => (r.ok ? r.text() : Promise.reject(new Error("couldn't open the file"))))
    .then((t) => { pre.textContent = t; })
    .catch((e) => { pre.textContent = e.message; });
  return el("div", { class: "preview" }, head, pre);
}

function renderDrafts() {
  const drafts = data.drafts;
  if (!drafts.length) {
    return el("p", { class: "empty", text: "No drafts yet. Tailored CVs (cv/main_*), cover letters (cover_letters/cover_*) and email drafts (drafts/emails/) show up here." });
  }
  if (!ui.draft || !drafts.some((d) => d.path === ui.draft)) {
    // Prefer a PDF so the first preview looks like the real thing.
    ui.draft = (drafts.find((d) => d.format === "pdf") || drafts[0]).path;
  }
  const groups = {};
  for (const d of drafts) (groups[d.group] = groups[d.group] || []).push(d);
  const list = el("div", { class: "groups" }, Object.keys(groups).sort().map((g) => el("div", {},
    el("h2", { text: humanize(g) }),
    el("ul", { class: "list", role: "listbox", "aria-label": humanize(g) }, groups[g].map((d) => el("li", {
      class: "item", role: "option", tabindex: "0", "aria-selected": d.path === ui.draft ? "true" : "false",
      onclick: () => { ui.draft = d.path; render(); },
      onkeydown: (e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); ui.draft = d.path; render(); } },
    },
      el("div", { class: "title", text: `${KIND_LABEL[d.kind]} · ${d.format.toUpperCase()}` }),
      meta(d.mark ? humanize(d.mark) : null, d.modified)))))));
  const current = drafts.find((d) => d.path === ui.draft);
  return el("section", { class: "split" }, list, draftPreview(current));
}

// ---------- filters ----------
// One entry per setting: [path, label, kind, hint]
const FILTER_FORM = [
  ["Where the job can be", [
    ["region.mode", "Region check", "select"],
    ["region.countries", "Countries you can work from", "list", "e.g. India, Singapore"],
    ["region.allow_region_locked", "Keep remote roles locked to another region", "bool"],
    ["workplace.allow", "Workplace", "checks"],
    ["workplace.onsite_cities", "Cities for hybrid or on-site", "list"],
  ]],
  ["Time zone", [
    ["timezone.home_utc_offset", "Your UTC offset (hours)", "number", "e.g. 5.5"],
    ["timezone.work_hours", "Your working hours (start, end)", "numbers", "9, 17"],
    ["timezone.min_overlap_hours", "Minimum overlap (hours)", "number"],
  ]],
  ["Pay", [
    ["pay.min_amount", "Minimum pay", "number", "blank for no minimum"],
    ["pay.currency", "In currency", "text", "USD"],
    ["pay.period", "Per", "select"],
    ["pay.keep_unlisted", "Keep roles that list no pay", "bool"],
    ["pay.rates_to_usd", "Exchange rates to USD", "json"],
  ]],
  ["Role", [
    ["role.types", "Role types", "checks"],
    ["role.min_duration_months", "Shortest length (months)", "number"],
    ["role.max_duration_months", "Longest length (months)", "number"],
    ["company.yc_only", "Y Combinator companies only", "bool"],
    ["company.stages", "Company stages", "checks"],
  ]],
  ["Fit and freshness", [
    ["skills.keywords", "Skills to look for", "list", "python, react"],
    ["skills.min_matches", "Minimum skills matched", "number"],
    ["posting.max_age_days", "Newest postings only (days)", "number", "blank for any age"],
    ["apply.methods", "How you can apply", "checks"],
    ["review_when_unknown", "Hold for review when unclear", "checks"],
  ]],
];

function getPath(obj, path) {
  return path.split(".").reduce((o, k) => (o == null ? undefined : o[k]), obj);
}

function setPath(obj, path, value) {
  const keys = path.split(".");
  let o = obj;
  for (const k of keys.slice(0, -1)) o = o[k] = o[k] && typeof o[k] === "object" ? o[k] : {};
  o[keys[keys.length - 1]] = value;
}

function field(path, label, kind, hint, config, choices) {
  const value = getPath(config, path);
  const id = "f-" + path.replace(/\./g, "-");
  let input;
  if (kind === "bool") {
    input = el("input", { type: "checkbox", id, "data-path": path, "data-kind": kind, checked: value ? true : null });
  } else if (kind === "select") {
    input = el("select", { id, "data-path": path, "data-kind": kind },
      (choices[path] || []).map((c) => el("option", { value: c, selected: c === value ? true : null, text: humanize(c) })));
  } else if (kind === "checks") {
    input = el("div", { class: "checks", "data-path": path, "data-kind": kind, role: "group", "aria-label": label },
      (choices[path] || []).map((c) => el("label", {},
        el("input", { type: "checkbox", value: c, checked: (value || []).includes(c) ? true : null }), humanize(c))));
  } else if (kind === "json") {
    input = el("textarea", { id, "data-path": path, "data-kind": kind, spellcheck: "false" });
    input.value = JSON.stringify(value || {}, null, 2);
  } else {
    let text = value;
    if (kind === "list" || kind === "numbers") text = (value || []).join(", ");
    input = el("input", { type: kind === "number" ? "number" : "text", step: kind === "number" ? "any" : null, id,
      "data-path": path, "data-kind": kind, placeholder: hint || null, value: text == null ? "" : String(text) });
  }
  return el("div", { class: "field" },
    kind === "checks" ? el("label", { text: label }) : el("label", { for: id, text: label }), input);
}

function readForm(form, base) {
  const config = JSON.parse(JSON.stringify(base));
  delete config._comment;
  for (const node of form.querySelectorAll("[data-path]")) {
    const path = node.dataset.path;
    const kind = node.dataset.kind;
    let value;
    if (kind === "bool") value = node.checked;
    else if (kind === "checks") value = [...node.querySelectorAll("input:checked")].map((i) => i.value);
    else if (kind === "list") value = node.value.split(",").map((s) => s.trim()).filter(Boolean);
    else if (kind === "numbers") value = node.value.split(",").map((s) => s.trim()).filter(Boolean).map(Number);
    else if (kind === "number") value = node.value.trim() === "" ? null : Number(node.value);
    else if (kind === "json") {
      try { value = JSON.parse(node.value || "{}"); } catch (_) { throw new Error("Exchange rates must be valid JSON"); }
    } else value = node.value.trim();
    setPath(config, path, value);
  }
  return config;
}

function renderFilters() {
  const view = data.filters;
  const status = el("span", { class: "status-line muted", role: "status" });
  const form = el("form", { class: "filters", novalidate: true },
    FILTER_FORM.map(([legend, fields]) => el("fieldset", {}, el("legend", { text: legend }),
      fields.map(([path, label, kind, hint]) => field(path, label, kind, hint, view.config, view.choices)))));
  const save = el("button", { type: "submit", class: "solid", text: "Save and re-check leads" });
  form.append(el("div", { class: "bar" }, save, status));
  form.addEventListener("submit", async (e) => {
    e.preventDefault();
    status.className = "status-line muted";
    status.textContent = "Saving…";
    save.disabled = true;
    try {
      const result = await api("/api/filters", { filters: readForm(form, view.config) });
      const c = result.rescreen || {};
      data = await api("/api/state");
      status.textContent = c.pass === undefined ? "Saved."
        : `Saved. ${c.pass} pass, ${c.review} need a look, ${c.fail} filtered out.`;
    } catch (err) {
      status.className = "status-line error";
      status.textContent = err.message;
    } finally {
      save.disabled = false;
    }
  });
  return el("section", {},
    el("p", { class: "summary", text: view.file_exists
      ? "Your job_filters.json. Saving re-checks every stored lead; nothing is deleted."
      : "No job_filters.json yet, so these are the neutral defaults. Saving creates the file." }),
    view.error ? el("p", { class: "error", text: `Your filters file has a problem: ${view.error}` }) : null,
    form);
}

// ---------- shell ----------
function render() {
  if (!data) return;
  document.getElementById("n-leads").textContent = String(data.leads.length);
  document.getElementById("n-applications").textContent = String(data.applications.length);
  document.getElementById("n-drafts").textContent = String(data.drafts.length);
  for (const a of document.querySelectorAll("#nav a")) {
    if (a.dataset.view === ui.view) a.setAttribute("aria-current", "page");
    else a.removeAttribute("aria-current");
  }
  page.classList.toggle("wide", ui.view === "drafts");
  const views = { leads: renderLeads, applications: renderApplications, drafts: renderDrafts, filters: renderFilters };
  main.replaceChildren(views[ui.view]());
}

function renderKeepingFocus() {
  const pos = document.activeElement && document.activeElement.selectionStart;
  render();
  const search = document.getElementById("lead-search");
  if (search) {
    search.focus();
    if (pos != null) search.setSelectionRange(pos, pos);
  }
}

function route() {
  const view = location.hash.replace("#", "");
  ui.view = ["leads", "applications", "drafts", "filters"].includes(view) ? view : "leads";
  render();
}

window.addEventListener("hashchange", route);
window.addEventListener("focus", () => { if (ui.view !== "filters") load(); });
route();
load();
