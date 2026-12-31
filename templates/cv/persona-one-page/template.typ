// One-page CV for tools/persona_cv.py. It holds no personal data: every word
// comes from cv.json, which persona_cv.py writes next to a copy of this file,
// so nothing in a posting or a persona is ever read as Typst markup.
#let cv = json("cv.json")
#let accent = rgb("#1f4e9c")

#set document(title: cv.name + " CV")
#set page(paper: "a4", margin: (x: 14mm, y: 12mm))
#set text(font: ("Liberation Sans", "Arial", "Helvetica"), size: 9.6pt, lang: "en")
#set par(leading: 0.45em, spacing: 0.5em, justify: false)
#set block(spacing: 0.5em)
#set list(indent: 0.6em, body-indent: 0.45em, spacing: 0.42em, marker: [•])

#let heading-line(title) = block(above: 1.05em, below: 0.6em, {
  text(size: 10.4pt, weight: "bold", fill: accent, upper(title))
  v(-0.3em)
  line(length: 100%, stroke: 0.6pt + accent)
})
#let row(left, right) = grid(columns: (1fr, auto), column-gutter: 8pt, left, right)
#let bullets(items) = if items.len() > 0 { list(..items.map(i => [#i])) }

#align(center)[
  #block(below: 0.5em, text(size: 19pt, weight: "bold", cv.name))
  #let bits = (cv.location, cv.contact.phone, cv.contact.email).filter(x => x != "")
  #let links = cv.contact.links.map(l => link(l.url, l.label))
  #text(size: 8.8pt, (bits.map(b => [#b]) + links).join([ | ]))
]

#for section in cv.sections {
  if section == "summary" and cv.summary != "" {
    heading-line("Summary")
    par(cv.summary)
  } else if section == "education" and cv.education.len() > 0 {
    heading-line("Education")
    for e in cv.education {
      row(strong(e.school), e.place)
      row(text(size: 9.2pt, (e.degree, e.detail).filter(x => x != "").join(", ")), text(size: 9.2pt, e.dates))
    }
  } else if section == "experience" and cv.experience.len() > 0 {
    heading-line("Work experience")
    for e in cv.experience {
      row(strong(e.org), e.place)
      row(emph(e.title), e.dates)
      bullets(e.highlights)
      v(0.2em)
    }
  } else if section == "projects" and cv.projects.len() > 0 {
    heading-line("Projects")
    for p in cv.projects {
      // GitHub for a repository, Link for any other https page, nothing for anything else.
      let code = if p.url.starts-with("https://github.com/") { (link(p.url)[(GitHub)],) } else if p.url.starts-with("https://") { (link(p.url)[(Link)],) } else { () }
      let links = code + if p.demo.starts-with("https://") { (link(p.demo)[(Demo)],) } else { () }
      row([#strong(p.name) #links.join(" ")], p.dates)
      if p.description != "" { text(size: 9.2pt, style: "italic", p.description) }
      bullets(p.highlights)
      v(0.2em)
    }
  } else if section == "skills" and cv.skills.len() > 0 {
    heading-line("Skills")
    for g in cv.skills.filter(g => g.items.len() > 0) {
      [#strong(g.group + ":") #g.items.join(" | ") \ ]
    }
  } else if section == "activities" and cv.activities.len() > 0 {
    heading-line("Activities")
    for a in cv.activities {
      row(strong(a.org), emph(a.title))
      bullets(a.highlights)
    }
  }
}
