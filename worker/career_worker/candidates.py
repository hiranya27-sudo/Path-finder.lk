from __future__ import annotations

import re
from collections.abc import Sequence

import psycopg
import spacy
from spacy.language import Language

from .extraction import Skill, SkillMatch


_EDGE_WORDS = {
    "ability",
    "abilities",
    "desired",
    "expertise",
    "experience",
    "familiarity",
    "knowledge",
    "preferred",
    "proficiency",
    "required",
    "requirement",
    "requirements",
    "skill",
    "skills",
}

_CONTEXT_CUES = {
    "database",
    "experience",
    "familiar",
    "framework",
    "knowledge",
    "language",
    "library",
    "platform",
    "programming",
    "proficient",
    "require",
    "skill",
    "stack",
    "technology",
    "tool",
}

_EDGE_PUNCTUATION = " \t\r\n,.;:!?()[]{}\"'"


def load_candidate_nlp() -> Language:
    try:
        return spacy.load("en_core_web_sm")
    except OSError as error:
        raise RuntimeError(
            "spaCy model en_core_web_sm is missing; rebuild the worker image"
        ) from error


def _normalize(term: str) -> str:
    return re.sub(r"\s+", " ", term).strip().casefold()


def propose_unknown_terms(
    text: str,
    nlp: Language,
    skills: Sequence[Skill],
    known_matches: Sequence[SkillMatch],
) -> list[str]:
    if not isinstance(text, str):
        raise TypeError("text must be a string")

    known_terms = {
        _normalize(term)
        for skill in skills
        for term in (skill.canonical_name, *skill.aliases)
    }
    known_spans = [(match.start_char, match.end_char) for match in known_matches]

    document = nlp(text)
    proposals: dict[str, str] = {}

    for chunk in document.noun_chunks:
        if chunk.root.pos_ not in {"NOUN", "PROPN"} or len(chunk) > 6:
            continue

        overlaps_known_match = any(
            match_start < chunk.end_char and match_end > chunk.start_char
            for match_start, match_end in known_spans
        )
        if overlaps_known_match:
            continue

        tokens = list(chunk)
        while tokens and tokens[-1].lemma_.casefold() in _EDGE_WORDS:
            tokens.pop()
        while tokens and (
            tokens[0].dep_ == "det"
            or tokens[0].lemma_.casefold() in _EDGE_WORDS
        ):
            tokens.pop(0)
        if not tokens:
            continue

        start = tokens[0].idx
        end = tokens[-1].idx + len(tokens[-1].text)
        term = text[start:end].strip(_EDGE_PUNCTUATION)
        normalized = _normalize(term)

        if (
            len(normalized) < 2
            or normalized in known_terms
            or normalized in _EDGE_WORDS
        ):
            continue

        context_start = max(0, chunk.start - 4)
        context_end = min(len(document), chunk.end + 4)
        context = document[context_start:context_end]
        has_skill_context = any(
            token.lemma_.casefold() in _CONTEXT_CUES for token in context
        )
        looks_named = any(
            token.pos_ == "PROPN" or token.text.isupper() for token in tokens
        )
        if not (has_skill_context or looks_named):
            continue

        proposals.setdefault(normalized, term)

    return list(proposals.values())


def record_candidate_observations(
    connection: psycopg.Connection,
    job_id: int,
    terms: Sequence[str],
) -> int:
    recorded = 0
    unique_terms = {_normalize(term): " ".join(term.split()) for term in terms}
    unique_terms.pop("", None)

    with connection.cursor() as cursor:
        for normalized, term in unique_terms.items():
            cursor.execute(
                """
                SELECT EXISTS (
                    SELECT 1
                    FROM skills
                    WHERE lower(canonical_name) = lower(%s)
                    UNION ALL
                    SELECT 1
                    FROM skill_aliases
                    WHERE lower(raw_term) = lower(%s)
                )
                """,
                (term, term),
            )
            if cursor.fetchone()[0]:
                continue

            cursor.execute(
                """
                INSERT INTO skill_candidates (raw_term)
                VALUES (%s)
                ON CONFLICT (lower(raw_term)) DO NOTHING
                RETURNING candidate_id
                """,
                (term,),
            )
            inserted_candidate = cursor.fetchone()

            if inserted_candidate is not None:
                candidate_id = inserted_candidate[0]
                status = "pending"
            else:
                cursor.execute(
                    """
                    SELECT candidate_id, status
                    FROM skill_candidates
                    WHERE lower(raw_term) = %s
                    FOR UPDATE
                    """,
                    (normalized,),
                )
                candidate = cursor.fetchone()
                if candidate is None:
                    raise RuntimeError(f"Could not retrieve candidate term {term!r}")
                candidate_id, status = candidate

            if status != "pending":
                continue

            cursor.execute(
                """
                INSERT INTO skill_candidate_observations (
                    candidate_id,
                    source_type,
                    source_event_key,
                    job_id
                )
                VALUES (%s, 'job', %s, %s)
                ON CONFLICT DO NOTHING
                RETURNING observation_id
                """,
                (candidate_id, f"job:{job_id}", job_id),
            )
            if cursor.fetchone() is None:
                continue

            cursor.execute(
                """
                UPDATE skill_candidates AS candidate
                SET frequency_count = GREATEST(
                        1,
                        (
                            SELECT count(*)::INTEGER
                            FROM skill_candidate_observations AS observation
                            WHERE observation.candidate_id =
                                  candidate.candidate_id
                        )
                    ),
                    last_seen_at = now()
                WHERE candidate.candidate_id = %s
                """,
                (candidate_id,),
            )
            recorded += 1

    return recorded
