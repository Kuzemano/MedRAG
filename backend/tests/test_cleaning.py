"""Tests for the OCR-cleanup heuristics in medrag.ingestion.cleaning."""

import pytest
from docling_core.types.doc import DocItemLabel, DoclingDocument, SectionHeaderItem, TextItem

from medrag.ingestion.cleaning import (
    clean_document,
    heading_level,
    is_continuation,
    is_junk_heading,
    is_junk_text,
    join_text,
    junk_score,
)


class TestJunkDetection:
    def test_empty_text_is_pure_noise(self):
        assert junk_score("") == 1.0

    def test_clean_sentence_scores_zero(self):
        assert junk_score("Анемијата е намалување на бројот на еритроцитите во крвта.") == 0.0

    @pytest.mark.parametrize("text", ["ј", ":", "4/", "АА ѓе јдоеје"])
    def test_figure_noise_is_junk(self, text):
        assert is_junk_text(text)

    def test_real_sentence_is_kept(self):
        assert not is_junk_text("Анемијата е намалување на бројот на еритроцитите во крвта.")

    def test_long_paragraph_with_some_noise_is_kept(self):
        noisy = "Анемијата е намалување на хемоглобинот ај бу. " * 10  # > 300 chars
        assert len(noisy) >= 300
        assert not is_junk_text(noisy)

    @pytest.mark.parametrize("text", ["Поглавје 1. АНЕМИИ", "1.2. Респираторна ацидоза", "А. АНЕМИИ", "а) преренална"])
    def test_numbered_headings_are_never_junk(self, text):
        assert not is_junk_heading(text)

    @pytest.mark.parametrize("text", ["ј", "Аа Бб"])
    def test_junk_headings(self, text):
        assert is_junk_heading(text)


class TestHeadingLevel:
    @pytest.mark.parametrize(
        ("text", "expected"),
        [
            ("Поглавје 3. Нарушувања", (1, True)),
            ("II НАРУШУВАЊА НА КРВТА", (2, True)),
            ("А. АНЕМИИ", (3, True)),
            ("1. Анемии", (4, True)),
            ("7.1. Хемолитички анемии", (5, True)),
            ("а) преренална олигурија", (5, True)),
            ("Сл. 3 Шема на хемопоезата", (6, False)),  # caption mislabelled as a heading
            ("Тука спаѓаат:", (6, False)),  # lead-in mislabelled as a heading
        ],
    )
    def test_structural_markers(self, text, expected):
        assert heading_level(text, structural_level=4) == expected

    def test_unnumbered_heading_is_child_of_last_numbered(self):
        assert heading_level("Хиповолемија", structural_level=4) == (5, False)


class TestParagraphJoining:
    def test_continuation_needs_open_sentence_and_lowercase_start(self):
        assert is_continuation("крвта е составена од", "плазма и клетки.")
        assert not is_continuation("крвта е течно ткиво.", "плазма и клетки.")
        assert not is_continuation("крвта е составена од", "Плазма и клетки.")

    def test_hyphenated_word_is_rejoined(self):
        assert join_text("компен-", "зација") == "компензација"

    def test_plain_join_adds_one_space(self):
        assert join_text("составена од ", " плазма") == "составена од плазма"


def _texts(doc: DoclingDocument) -> list[str]:
    return [item.text for item, _ in doc.iterate_items() if isinstance(item, TextItem)]


def test_clean_document_end_to_end():
    doc = DoclingDocument(name="synthetic")
    doc.add_text(label=DocItemLabel.TEXT, text="Автори: Петров и Илиевски")  # front matter
    doc.add_heading("Содржина", level=4)  # front matter
    doc.add_heading("Поглавје 2.", level=4)  # bare chapter marker ...
    doc.add_heading("ПАТОФИЗИОЛОГИЈА НА КРВТА", level=4)  # ... merged with its title
    doc.add_text(label=DocItemLabel.TEXT, text="Крвта е течно ткиво кое циркулира низ телото и е составена од")
    doc.add_text(label=DocItemLabel.TEXT, text="плазма и крвни клетки.")  # cut by a page break -> joined
    doc.add_text(label=DocItemLabel.TEXT, text="ј")  # OCR noise from a figure
    doc.add_heading("1. Анемии", level=4)
    doc.add_heading("- 1.2. Респираторна ацидоза", level=4)  # real heading with a bullet glued on
    doc.add_heading('" имунолошки механизми -', level=4)  # list item detected as a heading -> text
    doc.add_heading("Аа Бб", level=4)  # junk heading
    doc.add_formula("")  # empty formula

    stats = clean_document(doc)

    assert stats == {
        "front_matter": 2,
        "junk_text": 1,
        "junk_headings": 1,
        "empty_formulas": 1,
        "merged_headings": 1,
        "demoted_headings": 1,
        "joined_paragraphs": 1,
    }
    assert _texts(doc) == [
        "Поглавје 2. ПАТОФИЗИОЛОГИЈА НА КРВТА",
        "Крвта е течно ткиво кое циркулира низ телото и е составена од плазма и крвни клетки.",
        "1. Анемии",
        "1.2. Респираторна ацидоза",
        '" имунолошки механизми -',
    ]
    levels = {item.text: item.level for item, _ in doc.iterate_items() if isinstance(item, SectionHeaderItem)}
    assert levels == {
        "Поглавје 2. ПАТОФИЗИОЛОГИЈА НА КРВТА": 1,
        "1. Анемии": 4,
        "1.2. Респираторна ацидоза": 5,
    }
