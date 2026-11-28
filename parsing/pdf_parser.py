import threading
import time
from pathlib import Path
from docling.datamodel.accelerator_options import AcceleratorDevice, AcceleratorOptions
from docling.datamodel.base_models import InputFormat
from docling.datamodel.pipeline_options import HeadingHierarchyOptions, ThreadedPdfPipelineOptions
from docling.document_converter import DocumentConverter, PdfFormatOption
from rich.progress import (
    BarColumn,
    MofNCompleteColumn,
    Progress,
    SpinnerColumn,
    TextColumn,
    TimeElapsedColumn,
    TimeRemainingColumn,
)


class PDFParser:
    def __init__(self, output_dir: str = "parsed_markdown", do_ocr: bool = False):
        self.output_dir = Path(output_dir)

        pipeline_options = ThreadedPdfPipelineOptions(
            accelerator_options=AcceleratorOptions(
                num_threads=4,
                device=AcceleratorDevice.CUDA,
            ),
            do_ocr=do_ocr,
            heading_hierarchy_options=HeadingHierarchyOptions(
                enabled=True,
                max_level=4,
            ),
            layout_batch_size=8,
            table_batch_size=4,
            ocr_batch_size=4,
        )

        self.converter = DocumentConverter(
            format_options={
                InputFormat.PDF: PdfFormatOption(pipeline_options=pipeline_options)
            }
        )

        self.converter = DocumentConverter(
            format_options={
                InputFormat.PDF: PdfFormatOption(pipeline_options=pipeline_options)
            }
        )

    def parse(self, pdf_path: str, save_md: bool = True) -> dict:
        path = Path(pdf_path)

        if not path.exists():
            raise FileNotFoundError(path)

        result = self.converter.convert(str(path))
        document = result.document
        markdown = document.export_to_markdown()

        output_path = None
        if save_md:
            self.output_dir.mkdir(parents=True, exist_ok=True)
            output_path = self.output_dir / f"{"finito"}.md"
            output_path.write_text(markdown, encoding="utf-8")

        return {
            "filename": path.name,
            "markdown": markdown,
            "output_path": str(output_path) if output_path else None,
            "document": document,
        }

    def parse_many(self, pdf_paths: list[str], save_md: bool = True) -> list[dict]:
        results = []

        progress = Progress(
            SpinnerColumn(),
            TextColumn("[bold blue]{task.description}"),
            BarColumn(),
            MofNCompleteColumn(),
            TextColumn("Elapsed:"),
            TimeElapsedColumn(),
            TextColumn("ETA:"),
            TimeRemainingColumn(),
        )

        with progress:
            overall_task = progress.add_task("Overall batch", total=len(pdf_paths))
            current_task = progress.add_task("Current file: idle", total=None, visible=False)

            for pdf_path in pdf_paths:
                file_name = Path(pdf_path).name
                progress.reset(
                    current_task,
                    description=f"Current: {file_name}",
                    total=None,
                    visible=True,
                )

                done_event = threading.Event()
                holder: dict = {}

                def _run_convert():
                    try:
                        holder["parsed"] = self.parse(pdf_path, save_md=save_md)
                    except Exception as exc:
                        holder["error"] = exc
                    finally:
                        done_event.set()

                worker = threading.Thread(target=_run_convert, daemon=True)
                worker.start()

                while not done_event.is_set():
                    time.sleep(0.2)
                    progress.refresh()

                worker.join()

                if "error" in holder:
                    raise holder["error"]

                results.append(holder["parsed"])
                progress.update(overall_task, advance=1)

            progress.update(current_task, visible=False)

        return results


if __name__ == "__main__":
    parser = PDFParser(output_dir="example_pdfs", do_ocr=False)
    files = ["example_pdfs/full.pdf"]

    t0 = time.perf_counter()
    parsed_docs = parser.parse_many(files, save_md=True)
    total_elapsed = time.perf_counter() - t0

    print(f"\nFinished {len(parsed_docs)} file(s) in {total_elapsed:.2f}s")
    print("Saved to:", parsed_docs[0]["output_path"])