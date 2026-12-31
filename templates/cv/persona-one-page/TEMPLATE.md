# persona-one-page

The one-page CV that `tools/persona_cv.py` builds from `persona.json`. It is
not an `/add-template` template for `/apply`: it has no `[PLACEHOLDER]`
tokens, because every word comes from `cv.json`, written next to a copy of
this file for each job.

- **Source extension:** `.typ`
- **Compile command:** `typst compile --root <folder> cv.typ cv.pdf` (persona_cv.py runs it)
- **Fonts:** Liberation Sans, then Arial or Helvetica; Typst uses its own if none is installed
- **Page limit:** 1 (persona.json `rules.page_limit`)
- **Style:** A4, a blue heading rule per section, sections in the order `cv.json` gives
  (`SECTION_ORDER` in `tools/persona_cv.py`), skills as `Group: a | b | c`

Reading the data with `json()` instead of pasting it into the source means a
posting or a persona can never inject Typst markup or code.
