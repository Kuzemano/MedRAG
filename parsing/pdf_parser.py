
from pathlib import Path
from docling.document_converter import DocumentConverter


class PDFParser:
    def __init__(self):
        self.converter = DocumentConverter()

    def parse(self, pdf_path: str) -> dict:
        path = Path(pdf_path)

        if not path.exists():
            raise FileNotFoundError(path)

        result = self.converter.convert(str(path))
        document = result.document

        return {
            "filename": path.name,
            "markdown": document.export_to_markdown(),
            "document": document,
        }


if __name__ == "__main__":
    parser = PDFParser()

    result = parser.parse("example_pdfs/pato-1.pdf")

    print(result["markdown"][:3000])
