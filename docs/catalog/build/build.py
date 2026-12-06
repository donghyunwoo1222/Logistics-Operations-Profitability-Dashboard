"""docs/CATALOG.md -> docs/catalog/build/catalog.html -> docs/catalog/catalog.pdf (A4, headless Edge/Chrome).

Run from the repo root:  python docs/catalog/build/build.py   (needs: pip install markdown, Edge or Chrome installed)
"""
import pathlib
import shutil
import subprocess
import sys
import time

import markdown

ROOT = pathlib.Path(__file__).resolve().parents[3]
BUILD = ROOT / "docs" / "catalog" / "build"
SRC = ROOT / "docs" / "CATALOG.md"
HTML = BUILD / "catalog.html"
PDF = ROOT / "docs" / "catalog" / "catalog.pdf"

md = SRC.read_text(encoding="utf-8").replace("catalog/images/", "../images/")
body = markdown.markdown(md, extensions=["md_in_html", "tables", "fenced_code"])
css = (BUILD / "style.css").read_text(encoding="utf-8")
HTML.write_text(
    f'<!DOCTYPE html><html lang="ko"><head><meta charset="utf-8"><title>물류 운영·손익 대시보드 카탈로그</title>'
    f"<style>{css}</style></head><body>{body}</body></html>",
    encoding="utf-8",
)

CANDIDATES = [
    r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Google\Chrome\Application\chrome.exe",
]
browser = next((c for c in CANDIDATES if pathlib.Path(c).exists()), shutil.which("msedge") or shutil.which("chrome"))
if not browser:
    sys.exit("Edge/Chrome not found; open catalog.html and print to PDF (A4, no margins, background graphics on).")
PDF.unlink(missing_ok=True)
subprocess.run(
    [browser, "--headless", "--disable-gpu", "--no-pdf-header-footer", f"--print-to-pdf={PDF}", HTML.as_uri()],
    check=True,
)
# Edge can exit before the file is fully written: wait until the size stops changing.
last = -1
for _ in range(60):
    size = PDF.stat().st_size if PDF.exists() else 0
    if size and size == last:
        break
    last = size
    time.sleep(0.5)
else:
    sys.exit("PDF was not written")
print("wrote", PDF)
