"""PDF -> cleaned DoclingDocument -> heading-aware chunks (<stem>.chunks.jsonl), ready for embedding.

usage:
    python -m medrag.ingestion.parser                          # data/pdfs/pato-1.pdf
    python -m medrag.ingestion.parser data/pdfs/full.pdf [more.pdf ...]

Writes to <data dir>/parsed (see medrag.config). The device comes from MEDRAG_DEVICE (default: auto).
"""

import json
import re
import sys
import threading
import time
from pathlib import Path

from docling.datamodel.accelerator_options import AcceleratorDevice, AcceleratorOptions
from docling.datamodel.base_models import InputFormat
from docling.datamodel.pipeline_options import HeadingHierarchyOptions, ThreadedPdfPipelineOptions
from docling.document_converter import DocumentConverter, PdfFormatOption
from docling_core.transforms.chunker.hybrid_chunker import HybridChunker
from docling_core.transforms.chunker.tokenizer.huggingface import HuggingFaceTokenizer
from docling_core.types.doc import DoclingDocument
from rich.progress import (
    BarColumn,
    MofNCompleteColumn,
    Progress,
    SpinnerColumn,
    TextColumn,
    TimeElapsedColumn,
    TimeRemainingColumn,
)

from medrag.config import load_settings, resolve_device
from medrag.ingestion.cleaning import clean_document

# Must be the tokenizer of the embedding model, so chunk sizes are measured in its tokens.
EMBED_MODEL = "BAAI/bge-m3"
MAX_TOKENS = 512

DOCLING_DEVICES = {"cpu": AcceleratorDevice.CPU, "cuda": AcceleratorDevice.CUDA, "mps": AcceleratorDevice.MPS}


# Final sentence of a chunk that introduces what follows: "Главни причини за ... се:".
# The colon must follow a word or ")" ("може да биде :" is fine), not a full stop:
# OCR leaves stray ". :" after ordinary sentences.
LEAD_IN = re.compile(r"(?:^|\n|(?<=[.!?])\s)([^\n.!?]{1,300}[\w)]\s?:)\s*$")


def attach_lead_ins(records: list[dict]) -> list[dict]:
    """Make sure a list is never separated from the sentence that introduces it.

    HybridChunker can end a chunk on "... се:" and put the list in the next chunk, leaving one chunk
    with the question and another with the answer but no context. When the next chunk is in the same
    section or a sub-section of it ("...следните состојби :" -> "1. АЦИДОЗА"), the lead-in sentence
    is copied to the start of it. If the lead-in is the whole chunk, it is moved instead, and the
    then-empty chunk is dropped.
    """
    for current, following in zip(records, records[1:], strict=False):  # each record with the next one
        depth = len(current["headings"])
        if following["headings"][:depth] != current["headings"]:
            continue
        match = LEAD_IN.search(current["text"])
        if not match:
            continue
        lead_in = match.group(1).strip()
        following["text"] = f"{lead_in}\n{following['text']}"
        if current["text"].strip() == lead_in:
            current["text"] = ""
        if current["page_end"] is not None and following["page_start"] is not None:
            following["page_start"] = min(following["page_start"], current["page_end"])
    return [r for r in records if r["text"].strip()]


class PDFParser:
    """PDF -> cleaned DoclingDocument -> heading-aware chunks.

    For every PDF it writes to `output_dir`:
      <stem>.json          the cleaned DoclingDocument (re-chunk later without re-parsing)
      <stem>.md            markdown export, for reading/debugging
      <stem>.chunks.jsonl  one chunk per line, ready for embedding
    """

    def __init__(
        self,
        output_dir: str = "parsed",
        do_ocr: bool = False,
        embed_model: str = EMBED_MODEL,
        max_tokens: int = MAX_TOKENS,
        device: str | None = None,
    ):
        """device: auto | cpu | cuda | mps; None = MEDRAG_DEVICE from the environment (default auto)."""
        self.output_dir = Path(output_dir)
        self.device = resolve_device(device or load_settings().device)

        pipeline_options = ThreadedPdfPipelineOptions(
            accelerator_options=AcceleratorOptions(
                num_threads=4,
                device=DOCLING_DEVICES[self.device],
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
            format_options={InputFormat.PDF: PdfFormatOption(pipeline_options=pipeline_options)}
        )

        self.tokenizer = HuggingFaceTokenizer.from_pretrained(embed_model, max_tokens=max_tokens)
        self.chunker = HybridChunker(
            tokenizer=self.tokenizer,
            merge_peers=True,  # merge undersized neighbouring chunks that share the same headings
        )

    def parse(self, pdf_path: str, save: bool = True) -> dict:
        path = Path(pdf_path)
        if not path.exists():
            raise FileNotFoundError(path)

        document = self.converter.convert(str(path)).document
        cleaning_stats = clean_document(document)
        chunks = self.chunk(document, source=path.name)

        outputs = self._save(document, chunks, path.stem) if save else {}
        return {
            "filename": path.name,
            "document": document,
            "chunks": chunks,
            "cleaning": cleaning_stats,
            **outputs,
        }

    def chunk(self, document: DoclingDocument, source: str) -> list[dict]:
        records = []
        for chunk in self.chunker.chunk(dl_doc=document):
            pages = sorted({prov.page_no for item in chunk.meta.doc_items for prov in item.prov})
            records.append(
                {
                    "source": source,
                    "headings": chunk.meta.headings or [],
                    "page_start": pages[0] if pages else None,
                    "page_end": pages[-1] if pages else None,
                    "text": chunk.text,  # what you show the user / pass to the LLM
                }
            )

        records = attach_lead_ins(records)

        for i, record in enumerate(records):
            # Same format as HybridChunker.contextualize: one heading per line, then the text.
            embed_text = "\n".join([*record["headings"], record["text"]])
            record["chunk_index"] = i
            record["embed_text"] = embed_text  # what you embed
            record["n_tokens"] = self.tokenizer.count_tokens(embed_text)
        return records

    def rechunk(self, json_path: str, save: bool = True) -> list[dict]:
        """Chunk a saved <stem>.json again (e.g. after changing MAX_TOKENS) without re-parsing the PDF."""
        path = Path(json_path)
        document = DoclingDocument.load_from_json(path)
        stem = path.name.removesuffix(".json")
        chunks = self.chunk(document, source=f"{stem}.pdf")
        if save:
            self._write_chunks(chunks, path.with_name(f"{stem}.chunks.jsonl"))
        return chunks

    def _save(self, document: DoclingDocument, chunks: list[dict], stem: str) -> dict:
        self.output_dir.mkdir(parents=True, exist_ok=True)
        json_path = self.output_dir / f"{stem}.json"
        md_path = self.output_dir / f"{stem}.md"
        chunks_path = self.output_dir / f"{stem}.chunks.jsonl"

        document.save_as_json(json_path)
        md_path.write_text(document.export_to_markdown(), encoding="utf-8")
        self._write_chunks(chunks, chunks_path)
        return {"json_path": str(json_path), "md_path": str(md_path), "chunks_path": str(chunks_path)}

    @staticmethod
    def _write_chunks(chunks: list[dict], path: Path) -> None:
        with path.open("w", encoding="utf-8") as f:
            for record in chunks:
                f.write(json.dumps(record, ensure_ascii=False) + "\n")

    def parse_many(self, pdf_paths: list[str], save: bool = True) -> list[dict]:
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
                progress.reset(
                    current_task,
                    description=f"Current: {Path(pdf_path).name}",
                    total=None,
                    visible=True,
                )

                done_event = threading.Event()
                holder: dict = {}

                def _run_convert(pdf_path=pdf_path, holder=holder, done_event=done_event):
                    try:
                        holder["parsed"] = self.parse(pdf_path, save=save)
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
    sys.stdout.reconfigure(encoding="utf-8")  # Windows: redirected output is cp1252, can't print Cyrillic
    settings = load_settings()
    files = sys.argv[1:] or [str(settings.pdf_dir / "pato-1.pdf")]
    parser = PDFParser(output_dir=str(settings.parsed_dir), do_ocr=False)
    print(f"Parsing on {parser.device}")

    t0 = time.perf_counter()
    parsed_docs = parser.parse_many(files, save=True)
    total_elapsed = time.perf_counter() - t0

    print(f"\nFinished {len(parsed_docs)} file(s) in {total_elapsed:.2f}s")
    for doc in parsed_docs:
        tokens = [c["n_tokens"] for c in doc["chunks"]]
        print(
            f"{doc['filename']}: {len(tokens)} chunks, "
            f"tokens min/avg/max {min(tokens)}/{sum(tokens) // len(tokens)}/{max(tokens)}, "
            f"cleaned {doc['cleaning']}"
        )
        print("  ->", doc["chunks_path"])
