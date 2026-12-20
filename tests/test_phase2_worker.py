import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from io import BytesIO
from unittest.mock import MagicMock, Mock, patch

from docx import Document

from worker.career_worker.candidates import (
    load_candidate_nlp,
    propose_unknown_terms,
)
from worker.career_worker.extraction import (
    Skill,
    SkillExtractor,
    extract_document_text,
    load_skill_store,
)

from worker.career_worker.ingestion import (
    FixtureJobSource,
    load_fixture_jobs,
    validate_source_key,
)


ROOT = Path(__file__).resolve().parents[1]
FIXTURE_PATH = ROOT / "worker" / "career_worker" / "fixtures" / "jobs.json"


class FixtureJobTests(unittest.TestCase):
    def test_fixture_jobs_are_valid_and_have_stable_source_ids(self) -> None:
        source = FixtureJobSource(FIXTURE_PATH)
        self.assertEqual(source.source_key, "fixture")
        self.assertTrue(source.is_fixture)
        self.assertTrue(source.fetch_jobs())

    def test_loader_rejects_duplicate_source_ids(self) -> None:
        fixture = [
            {"source_job_id": "duplicate", "title": "First", "description": "First"},
            {"source_job_id": "duplicate", "title": "Second", "description": "Second"},
        ]
        with TemporaryDirectory() as directory:
            path = Path(directory) / "jobs.json"
            path.write_text(json.dumps(fixture), encoding="utf-8")

            with self.assertRaisesRegex(ValueError, "Duplicate fixture source_job_id"):
                load_fixture_jobs(path)

    def test_loader_rejects_timestamps_without_timezone(self) -> None:
        fixture = [
            {
                "source_job_id": "naive-date",
                "title": "Posting",
                "description": "Description",
                "posted_at": "2026-01-05T00:00:00",
            }
        ]
        with TemporaryDirectory() as directory:
            path = Path(directory) / "jobs.json"
            path.write_text(json.dumps(fixture), encoding="utf-8")

            with self.assertRaisesRegex(ValueError, "must include a timezone"):
                load_fixture_jobs(path)

    def test_fixture_adapter_contract(self) -> None:
        source = FixtureJobSource(FIXTURE_PATH)
        jobs = source.fetch_jobs()

        self.assertEqual(source.source_key, "fixture")
        self.assertTrue(source.is_fixture)
        self.assertTrue(jobs)
        self.assertTrue(all(job.source_job_id for job in jobs))

    def test_valid_source_keys(self) -> None:
        for source_key in ("fixture", "jobs_api", "sri-lanka-jobs"):
            with self.subTest(source_key=source_key):
                self.assertEqual(validate_source_key(source_key), source_key)

    def test_invalid_source_keys(self) -> None:
        invalid_keys = ("", "Fixture", "job source", "../jobs", "x" * 64)

        for source_key in invalid_keys:
            with self.subTest(source_key=source_key):
                with self.assertRaises(ValueError):
                    validate_source_key(source_key)


class SkillExtractionTests(unittest.TestCase):
    def test_matches_canonical_names_and_aliases_case_insensitively(self) -> None:
        extractor = SkillExtractor(
            [
                Skill(1, "Python", ("py", "python3")),
                Skill(2, "Cloud"),
                Skill(3, "Cloud Platform"),
            ]
        )

        matches = extractor.extract("PYTHON3 and Cloud Platform")

        self.assertEqual(
            [(match.skill_id, match.matched_text) for match in matches],
            [(1, "PYTHON3"), (3, "Cloud Platform")],
        )

    def test_rejects_an_alias_shared_by_different_skills(self) -> None:
        with self.assertRaisesRegex(ValueError, "maps to multiple skills"):
            SkillExtractor(
                [
                    Skill(1, "Python", ("js",)),
                    Skill(2, "JavaScript", ("JS",)),
                ]
            )

    def test_extracts_text_from_synthetic_docx_in_memory(self) -> None:
        document = Document()
        document.add_paragraph("Synthetic test document mentioning Python.")

        buffer = BytesIO()
        document.save(buffer)

        text = extract_document_text("synthetic.docx", buffer.getvalue())

        self.assertIn("Python", text)

    def test_extracts_text_from_pdf_reader(self) -> None:
        with patch("worker.career_worker.extraction.PdfReader") as reader_factory:
            reader = reader_factory.return_value
            reader.is_encrypted = False
            page = Mock()
            page.extract_text.return_value = "Synthetic PDF text mentioning Python."
            reader.pages = [page]

            text = extract_document_text("synthetic.pdf", b"synthetic PDF bytes")

        self.assertEqual(text, "Synthetic PDF text mentioning Python.")

    def test_rejects_unsupported_document_type(self) -> None:
        with self.assertRaisesRegex(ValueError, "Only PDF and DOCX"):
            extract_document_text("resume.txt", b"synthetic text")

    def test_rejects_documents_over_size_limit(self) -> None:
        oversized_content = b"x" * (10 * 1024 * 1024 + 1)

        with self.assertRaisesRegex(ValueError, "10 MiB"):
            extract_document_text("synthetic.docx", oversized_content)

    def test_loads_skills_and_aliases_from_skill_store(self) -> None:
        connection = MagicMock()
        cursor = connection.cursor.return_value.__enter__.return_value
        cursor.fetchall.return_value = [
            (45, "Rust", ["rust-lang"]),
        ]

        skills = load_skill_store(connection)
        matches = SkillExtractor(skills).extract("RUST-LANG")

        self.assertEqual(len(skills), 1)
        self.assertEqual(matches[0].skill_id, 45)
        self.assertEqual(matches[0].canonical_name, "Rust")
        self.assertIn("FROM skills AS s", cursor.execute.call_args.args[0])

    def test_proposes_unknown_term_and_excludes_known_skill(self) -> None:
        skills = [Skill(45, "Python")]
        extractor = SkillExtractor(skills)
        text = "Required skill: Rust. Python is also required."

        matches = extractor.extract(text)
        proposals = propose_unknown_terms(
            text,
            load_candidate_nlp(),
            skills,
            matches,
        )

        self.assertEqual(proposals, ["Rust"])

    def test_rejects_an_empty_skill_store(self) -> None:
        connection = MagicMock()
        cursor = connection.cursor.return_value.__enter__.return_value
        cursor.fetchall.return_value = []

        with self.assertRaisesRegex(RuntimeError, "SkillStore is empty"):
            load_skill_store(connection)


if __name__ == "__main__":
    unittest.main()
