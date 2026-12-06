"""Tests for chunk post-processing and the chunk record format in medrag.ingestion.parser."""

from docling_core.types.doc import DocItemLabel, DoclingDocument

from medrag.ingestion.parser import PDFParser, attach_lead_ins


def record(text, headings=("Анемии",), page_start=1, page_end=1):
    return {"text": text, "headings": list(headings), "page_start": page_start, "page_end": page_end}


class TestAttachLeadIns:
    def test_lead_in_is_copied_to_the_list_that_follows(self):
        records = [record("Анемијата има многу причини. Главни причини се:"), record("1. Крвавење\n2. Железо")]

        result = attach_lead_ins(records)

        assert [r["text"] for r in result] == [
            "Анемијата има многу причини. Главни причини се:",
            "Главни причини се:\n1. Крвавење\n2. Железо",
        ]

    def test_chunk_that_is_only_a_lead_in_is_moved_and_dropped(self):
        records = [record("Главни причини се:", page_end=4), record("1. Крвавење", page_start=5, page_end=5)]

        result = attach_lead_ins(records)

        assert len(result) == 1
        assert result[0]["text"] == "Главни причини се:\n1. Крвавење"
        assert result[0]["page_start"] == 4  # the citation now covers the page the lead-in was on

    def test_lead_in_does_not_cross_into_another_section(self):
        records = [record("Главни причини се:", headings=["Анемии"]), record("Текст.", headings=["Леукемии"])]

        result = attach_lead_ins([dict(r) for r in records])

        assert result == records

    def test_stray_ocr_colon_after_a_sentence_is_not_a_lead_in(self):
        records = [record("Ова е обична реченица. :"), record("Следниот пасус.")]

        assert attach_lead_ins([dict(r) for r in records]) == records


def test_chunk_records_have_the_format_the_encoder_expects():
    doc = DoclingDocument(name="synthetic")
    doc.add_heading("Поглавје 1. Крв", level=1)
    doc.add_text(label=DocItemLabel.TEXT, text="Крвта е течно ткиво.")
    doc.add_heading("1. Анемии", level=2)
    doc.add_text(label=DocItemLabel.TEXT, text="Анемијата е намалување на хемоглобинот.")

    chunks = PDFParser(device="cpu").chunk(doc, source="synthetic.pdf")

    assert [c["chunk_index"] for c in chunks] == list(range(len(chunks)))
    for c in chunks:
        assert c["source"] == "synthetic.pdf"
        assert c["embed_text"] == "\n".join([*c["headings"], c["text"]])
        assert c["n_tokens"] > 0
        assert c["page_start"] is None and c["page_end"] is None  # synthetic doc has no page provenance
    assert any("Анемијата" in c["text"] for c in chunks)
