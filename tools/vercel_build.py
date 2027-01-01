#!/usr/bin/env python3
"""Copy what the hosted dashboard needs into vercel/, ready for `vercel deploy`.

vercel/ is the Vercel project's root, so only it is uploaded: api/index.py (the entry point),
api/_lib/ (the stdlib modules tools/hosted.py imports) and public/ (the dashboard's page).
It copies code only: no settings file, persona, CV or token is ever placed there, and it
refuses to run if one already is.

Usage:
  python3 tools/vercel_build.py
"""

import ast
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TOOLS = ROOT / "tools"
OUT = ROOT / "vercel"
SHELL = ["index.html", "app.js", "app.css", "icon.svg", "icon-192.png", "icon-512.png", "icon-maskable-512.png",
         "manifest.webmanifest", "sw.js"]
# Never uploaded, whatever a later change copies in by mistake.
PRIVATE = {"persona.json", "project_memory.json", "pipeline_settings.json", "job_filters.json", "fit_profile.json",
           "job_watchlist.json", "seen_jobs.json", "outreach.json", "notion_store.json", ".env"}


def local_imports(module: str, seen: set | None = None) -> set:
    """The tools/ modules `module` imports, directly or through others."""
    seen = set() if seen is None else seen
    if module in seen:
        return seen
    seen.add(module)
    tree = ast.parse((TOOLS / f"{module}.py").read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        names = [a.name for a in node.names] if isinstance(node, ast.Import) else \
            [node.module] if isinstance(node, ast.ImportFrom) and node.module else []
        for name in names:
            top = name.split(".")[0]
            if (TOOLS / f"{top}.py").is_file():
                local_imports(top, seen)
    return seen


def build(out: Path = OUT) -> dict:
    lib, public = out / "api" / "_lib", out / "public"
    for folder in (lib, public):
        if folder.exists():
            shutil.rmtree(folder)
        folder.mkdir(parents=True)
    modules = sorted(local_imports("hosted") | local_imports("dashboard"))
    for name in modules:
        shutil.copy2(TOOLS / f"{name}.py", lib / f"{name}.py")
    for name in SHELL:
        if (TOOLS / "dashboard" / name).is_file():
            shutil.copy2(TOOLS / "dashboard" / name, public / name)
    html = (public / "index.html").read_text(encoding="utf-8").replace("__TOKEN__", "hosted")
    (public / "index.html").write_text(html, encoding="utf-8")
    sw = public / "sw.js"
    if sw.is_file():
        sw.write_text(sw.read_text(encoding="utf-8").replace("__VERSION__", "hosted"), encoding="utf-8")
    found = sorted(p.name for p in out.rglob("*") if p.name in PRIVATE)
    if found:
        raise SystemExit(f"refusing: {', '.join(found)} must never be in vercel/")
    return {"modules": modules, "files": sorted(p.name for p in public.iterdir())}


if __name__ == "__main__":
    report = build()
    print(f"vercel/ is ready: {len(report['modules'])} modules and {len(report['files'])} page files.")
    sys.exit(0)
