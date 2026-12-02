from pathlib import Path
import pymupdf

doc = pymupdf.open("data/pdfs/pato-1.pdf")
md_text = doc.to_markdown()
Path("backend/scripts/book_pymupdf.md").write_text(md_text, encoding="utf-8")
print("Done!")