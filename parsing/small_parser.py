from pathlib import Path
import pymupdf

doc = pymupdf.open("example_pdfs/pato-1.pdf")
md_text = doc.to_markdown()
Path("parsing/book_pymupdf.md").write_text(md_text, encoding="utf-8")
print("Done!")