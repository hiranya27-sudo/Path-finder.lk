from __future__ import annotations

from dataclasses import dataclass
from io import BytesIO
from pathlib import Path
from typing import Sequence

import psycopg
import spacy
from docx import Document
from pypdf import PdfReader
from spacy.matcher import PhraseMatcher


MAX_DOCUMENT_BYTES = 10 * 1024 * 1024


@dataclass(frozen=True)
class Skill:
    skill_id: int
    canonical_name: str
    aliases: tuple[str, ...] = ()


@dataclass(frozen=True)
class SkillMatch:
    skill_id: int
    canonical_name: str
    matched_text: str
    start_char: int
    end_char: int


class SkillExtractor:
    def __init__(self, skills: Sequence[Skill]) -> None:
        if not skills:
            raise ValueError("At least one skill is required")

        self._nlp = spacy.blank("en")
        self._matcher = PhraseMatcher(self._nlp.vocab, attr="LOWER")
        self._skills_by_match_id: dict[int, Skill] = {}
        term_owners: dict[str, int] = {}
        seen_skill_ids: set[int] = set()

        for skill in skills:
            if type(skill.skill_id) is not int or skill.skill_id <= 0:
                raise ValueError("skill_id must be a positive integer")
            if skill.skill_id in seen_skill_ids:
                raise ValueError(f"Duplicate skill_id: {skill.skill_id}")
            seen_skill_ids.add(skill.skill_id)

            if (
                not isinstance(skill.canonical_name, str)
                or not skill.canonical_name.strip()
            ):
                raise ValueError("canonical_name must be non-empty")
            if not isinstance(skill.aliases, tuple):
                raise ValueError("aliases must be a tuple of strings")

            patterns_by_key: dict[str, str] = {}
            terms = (skill.canonical_name, *skill.aliases)

            for term in terms:
                if not isinstance(term, str) or not term.strip():
                    raise ValueError(
                        "Skill names and aliases must be non-empty strings"
                    )

                cleaned_term = " ".join(term.split())
                normalized_term = cleaned_term.casefold()
                owner = term_owners.get(normalized_term)

                if owner is not None and owner != skill.skill_id:
                    raise ValueError(
                        f"Skill term maps to multiple skills: {cleaned_term}"
                    )

                term_owners[normalized_term] = skill.skill_id
                patterns_by_key[normalized_term] = cleaned_term

            label = f"SKILL_{skill.skill_id}"
            patterns = [self._nlp.make_doc(term) for term in patterns_by_key.values()]
            self._matcher.add(label, patterns)
            match_id = self._nlp.vocab.strings[label]
            self._skills_by_match_id[match_id] = skill

    def extract(self, text: str) -> list[SkillMatch]:
        if not isinstance(text, str):
            raise TypeError("text must be a string")

        document = self._nlp.make_doc(text)
        candidates: list[SkillMatch] = []

        for match_id, start, end in self._matcher(document):
            skill = self._skills_by_match_id[match_id]
            span = document[start:end]
            candidates.append(
                SkillMatch(
                    skill_id=skill.skill_id,
                    canonical_name=skill.canonical_name,
                    matched_text=span.text,
                    start_char=span.start_char,
                    end_char=span.end_char,
                )
            )

        candidates.sort(
            key=lambda match: (
                match.start_char,
                -(match.end_char - match.start_char),
                match.skill_id,
            )
        )

        # Prefer the longest phrase when taxonomy entries overlap.
        selected: list[SkillMatch] = []
        last_end = 0
        for match in candidates:
            if match.start_char < last_end:
                continue
            selected.append(match)
            last_end = match.end_char

        return selected


def load_skill_store(connection: psycopg.Connection) -> list[Skill]:
    with connection.cursor() as cursor:
        cursor.execute(
            """
            SELECT
                s.skill_id,
                s.canonical_name,
                COALESCE(
                    array_agg(a.raw_term ORDER BY lower(a.raw_term))
                        FILTER (WHERE a.alias_id IS NOT NULL),
                    ARRAY[]::TEXT[]
                ) AS aliases
            FROM skills AS s
            LEFT JOIN skill_aliases AS a
                ON a.skill_id = s.skill_id
            GROUP BY s.skill_id, s.canonical_name
            ORDER BY lower(s.canonical_name), s.skill_id
            """
        )
        rows = cursor.fetchall()

    if not rows:
        raise RuntimeError(
            "SkillStore is empty; apply the taxonomy seed or import skills"
        )

    return [
        Skill(
            skill_id=skill_id,
            canonical_name=canonical_name,
            aliases=tuple(aliases),
        )
        for skill_id, canonical_name, aliases in rows
    ]


def extract_document_text(filename: str, content: bytes) -> str:
    if not isinstance(filename, str) or not filename.strip():
        raise ValueError("filename must be non-empty")
    if not isinstance(content, bytes) or not content:
        raise ValueError("content must be non-empty bytes")
    if len(content) > MAX_DOCUMENT_BYTES:
        raise ValueError("document exceeds the 10 MiB size limit")

    extension = Path(filename).suffix.casefold()

    if extension == ".pdf":
        reader = PdfReader(BytesIO(content), strict=False)
        if reader.is_encrypted:
            raise ValueError("Encrypted PDFs are not supported")

        parts = [page.extract_text() or "" for page in reader.pages]

    elif extension == ".docx":
        document = Document(BytesIO(content))
        parts = [paragraph.text for paragraph in document.paragraphs]

        for table in document.tables:
            for row in table.rows:
                cells = [cell.text.strip() for cell in row.cells]
                row_text = "\t".join(cell for cell in cells if cell)
                if row_text:
                    parts.append(row_text)

    else:
        raise ValueError("Only PDF and DOCX documents are supported")

    text = "\n".join(part.strip() for part in parts if part and part.strip())
    if not text:
        raise ValueError("Document contains no selectable text; OCR is not implemented")

    return text
