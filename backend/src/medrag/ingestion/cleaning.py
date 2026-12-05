"""Clean a DoclingDocument before chunking.

The PDFs' text layer comes from an old OCR pass, so the document has:
  * junk text OCR'd out of figures ("ј", "АА ѓе јдоеје", ...)
  * junk headings made from figure text
  * a flat heading hierarchy (almost every heading is level 4)
  * Roman-numeral section markers misread (I -> Т/Г/1, II -> П/Пп, III -> Ш, IV -> Ту, V -> У)
  * front matter (authors, table of contents) before chapter 1
  * list items / sentence fragments detected as headings, and bullets glued onto real headings
  * paragraphs cut in two by a page break or a figure

All rules here are heuristics tuned on pato-1; adjust the patterns when a new book breaks them.
"""

import re

from docling_core.types.doc import (
    DocItemLabel,
    DoclingDocument,
    FormulaItem,
    ListItem,
    SectionHeaderItem,
    TextItem,
    TitleItem,
)

UPPER = "А-ШЃЌЉЊЏЅЈ"

# Chapter number may itself be misread ("Поглавје Ч." = 4, "Поглавје б." = 6).
CHAPTER = re.compile(r"^Поглавје\s+[\dIVXЧб]{1,3}\b", re.IGNORECASE)
BARE_CHAPTER = re.compile(r"^Поглавје\s+[\dIVXЧб]{1,3}\.?\s*$", re.IGNORECASE)
# Roman numeral (real or a common OCR misread) as a standalone token, then a capitalised word.
ROMAN = re.compile(rf"^(?:[IVX]{{1,4}}|Т|Г|1|Пп|П|ЦП|Ш|ШЕ|Ту|Ти|Ју|У|Уп|УП|ЧТ)\s+(?=[{UPPER}])")
LETTER = re.compile(rf"^[АБВГДЕ][.,]\s*[{UPPER}а-ш]")  # "А. АНЕМИИ", "А,Дисеришроцоезни"
NUMBERED = re.compile(r"^(\d+(?:\.\d+)*)\.\s*\S")  # "1. ...", "7.1. ...", "3.Нарушувања"
SUBLETTER = re.compile(r"^[а-ѓ]\)\s*\S")  # "а) преренална олигурија"
CAPTION = re.compile(r"^(Сл|Таб|Слика|Табела)\s*\.?\s*\d", re.IGNORECASE)
# Heading cut mid-phrase ("Хемодинамски нарушувања при" + "МИТРАЛНА СТЕНОЗА") -> join with the next heading.
DANGLING = re.compile(r"\b(на|и|во|со|за|при|кон|од|до|по|меѓу)\s*$", re.IGNORECASE)

# Short Macedonian function words, so real text isn't flagged for having many short words.
STOPWORDS = {
    "а", "е", "и", "о", "у", "в", "с", "во", "на", "ка", "се", "од", "со", "за", "до", "по",
    "ги", "го", "ја", "ќе", "да", "не", "ни", "му", "ме", "те", "ли", "ад", "др", "тн",
}
MIXED_CASE = re.compile(rf"[а-шѓќљњџѕј][{UPPER}]")  # "СриВ", "идБАКИ"

MAX_LEVEL = 6


def junk_score(text: str) -> float:
    """0 = clean text, 1 = pure noise. Based on non-stopword short tokens and case flips."""
    words = re.findall(r"\w+", text)
    if not words:
        return 1.0
    # Numbers ("50-60", "6.7") are legitimate content, not noise.
    short = sum(1 for w in words if len(w) <= 2 and not w.isdigit() and w.lower() not in STOPWORDS)
    mixed = sum(1 for w in words if MIXED_CASE.search(w))
    # Case flips are a weaker signal: italic т->Ш misreads put them in real words too ("концентрацијаШа").
    return min(1.0, (short + mixed) / len(words))


def is_junk_text(text: str) -> bool:
    text = text.strip()
    if len(re.findall(r"[^\W\d_]", text)) < 4:  # fewer than 4 letters: "ј", ":", "4/"
        return True
    # Long paragraphs with a bit of noise are still worth keeping.
    return len(text) < 300 and junk_score(text) > 0.35


def is_junk_heading(text: str) -> bool:
    text = text.strip()
    if any(p.match(text) for p in (CHAPTER, NUMBERED, LETTER, SUBLETTER)):
        return False  # numbered headings are real even when OCR mangled the words
    return len(re.findall(r"[^\W\d_]", text)) < 4 or junk_score(text) > 0.25


def heading_level(text: str, structural_level: int) -> tuple[int, bool]:
    """Return (level, is_structural) for a heading, given the level of the last numbered heading."""
    text = text.strip()
    if CHAPTER.match(text):
        return 1, True
    if NUMBERED.match(text):
        depth = NUMBERED.match(text).group(1).count(".") + 1
        return min(3 + depth, MAX_LEVEL), True
    if ROMAN.match(text):
        return 2, True
    if LETTER.match(text):
        return 3, True
    if SUBLETTER.match(text):
        return 5, True
    if CAPTION.match(text) or text.endswith(":"):
        # Captions and lead-ins ("Тука спаѓаат:") mislabelled as headings: deepest level,
        # so they don't become a parent of the following sections.
        return MAX_LEVEL, False
    # Unnumbered heading: child of the last numbered one.
    return min(structural_level + 1, MAX_LEVEL), False


PARAGRAPH_LABELS = {DocItemLabel.TEXT, DocItemLabel.PARAGRAPH}
# Bullet glyph in front of a heading: '" ', '- ', '•', or 1-2 garbage letters OCR'd from a bullet
# ("жх Тубулоинтерстициски...", "ик Селективни..."). '"5јеер-арпеа"-синдром' is a real heading,
# so a quote only counts when followed by a space.
BULLET_PREFIX = re.compile(rf"^(?:[\"„“]\s+|[-–•*]+\s*|[а-шѓќљњџѕј]{{1,2}}\s+(?=[{UPPER}\d]))")
# What remains starts with a lowercase word (but not "а) ..."): a list item or sentence, not a heading.
LOWERCASE_START = re.compile(r"^[а-шѓќљњџѕј](?!\))")
ENDS_SENTENCE = re.compile(r"[.!?:;)\]»\"…]\s*$")  # ':' counts: a lead-in is handled by the chunker
STARTS_LOWER = re.compile(r"^[\s\"„(]*[a-zа-шѓќљњџѕј]")
HYPHEN_BREAK = re.compile(r"[a-zа-шѓќљњџѕј]-\s*$")  # "компен-" + "зација"


def is_continuation(previous: str, current: str) -> bool:
    return not ENDS_SENTENCE.search(previous) and bool(STARTS_LOWER.match(current))


def join_text(previous: str, current: str) -> str:
    previous, current = previous.rstrip(), current.lstrip()
    if HYPHEN_BREAK.search(previous):
        return previous[:-1] + current
    return f"{previous} {current}"


def clean_document(doc: DoclingDocument, drop_front_matter: bool = True) -> dict:
    """Clean `doc` in place and return counts of what was changed."""
    items = [item for item, _ in doc.iterate_items()]
    to_delete = []
    stats = {
        "front_matter": 0,
        "junk_text": 0,
        "junk_headings": 0,
        "empty_formulas": 0,
        "merged_headings": 0,
        "demoted_headings": 0,
        "joined_paragraphs": 0,
    }

    if drop_front_matter:
        first_chapter = next(
            (i for i, it in enumerate(items) if isinstance(it, SectionHeaderItem) and CHAPTER.match(it.text)),
            None,
        )
        if first_chapter:
            to_delete.extend(items[:first_chapter])
            stats["front_matter"] = first_chapter
            items = items[first_chapter:]

    structural_level = 0
    prev_header = None
    prev_text = None  # last kept paragraph/list item, candidate for a continuation
    for item in items:
        if isinstance(item, SectionHeaderItem):
            prev_text = None  # never join text across a heading
            if is_junk_heading(item.text):
                to_delete.append(item)
                stats["junk_headings"] += 1
                continue
            # "Поглавје 2." + "ПАТОФИЗИОЛОГИЈА НА ...", or a heading cut mid-phrase -> one heading.
            if prev_header is not None and (
                BARE_CHAPTER.match(prev_header.text) or DANGLING.search(prev_header.text)
            ):
                prev_header.text = f"{prev_header.text.strip()} {item.text.strip()}"
                prev_header.orig = prev_header.text
                to_delete.append(item)
                stats["merged_headings"] += 1
                continue
            bullet = BULLET_PREFIX.match(item.text)
            if bullet and not LOWERCASE_START.match(item.text[bullet.end():]):
                # Real heading with a bullet in front ("- 1.2. Респираторна ацидоза"): keep it, drop the bullet.
                item.text = item.orig = item.text[bullet.end():]
            elif bullet or LOWERCASE_START.match(item.text):
                # A list item / sentence fragment that layout detection called a heading
                # (e.g. '" имунолошки механизми -'). Turn it back into text so it stays in its section.
                text_item = doc.insert_text(
                    sibling=item,
                    label=DocItemLabel.TEXT,
                    text=item.text,
                    orig=item.orig,
                    prov=item.prov[0] if item.prov else None,
                )
                text_item.prov.extend(item.prov[1:])
                to_delete.append(item)
                stats["demoted_headings"] += 1
                prev_header = None
                prev_text = text_item
                continue
            level, structural = heading_level(item.text, structural_level)
            item.level = level
            if structural:
                structural_level = level
            prev_header = item
            continue

        prev_header = None
        if isinstance(item, FormulaItem) and not item.text.strip():
            to_delete.append(item)
            stats["empty_formulas"] += 1
        elif (
            isinstance(item, TextItem)
            and not isinstance(item, (ListItem, TitleItem))
            and is_junk_text(item.text)
        ):
            to_delete.append(item)
            stats["junk_text"] += 1
        elif (
            prev_text is not None
            and item.label in PARAGRAPH_LABELS
            and is_continuation(prev_text.text, item.text)
        ):
            # Paragraph cut by a page break (or a figure): glue it back onto its first half.
            prev_text.text = join_text(prev_text.text, item.text)
            prev_text.orig = prev_text.text
            prev_text.prov.extend(item.prov)  # keep both pages for citations
            to_delete.append(item)
            stats["joined_paragraphs"] += 1
        elif isinstance(item, ListItem) or (isinstance(item, TextItem) and item.label in PARAGRAPH_LABELS):
            prev_text = item

    if to_delete:
        doc.delete_items(node_items=to_delete)
    return stats
