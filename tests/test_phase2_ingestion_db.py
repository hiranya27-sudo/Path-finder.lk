import os
import unittest
import uuid

try:
    import psycopg
except ImportError:
    psycopg = None

from worker.career_worker.ingestion import JobPosting, ingest_job_source
from worker.career_worker.candidates import record_candidate_observations


class StaticJobSource:
    def __init__(
        self,
        source_key: str,
        jobs: list[JobPosting],
        is_fixture: bool = False,
        error: Exception | None = None,
    ) -> None:
        self.source_key = source_key
        self.jobs = jobs
        self.is_fixture = is_fixture
        self.error = error

    def fetch_jobs(self) -> list[JobPosting]:
        if self.error is not None:
            raise self.error
        return self.jobs


class IngestionDatabaseTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.database_url = os.getenv("TEST_DATABASE_URL")
        if not cls.database_url:
            raise unittest.SkipTest("TEST_DATABASE_URL is not set")
        if psycopg is None:
            raise RuntimeError(
                "Install worker/requirements.txt to run PostgreSQL integration tests"
            )

        conninfo = psycopg.conninfo.conninfo_to_dict(cls.database_url)
        if conninfo.get("dbname") != "phase2_test":
            raise RuntimeError(
                "Refusing to run integration tests: database name must be "
                "'phase2_test'"
            )

    def setUp(self) -> None:
        self.source_keys: list[str] = []

    def connect(self):
        return psycopg.connect(self.database_url)

    def ingest(self, source: StaticJobSource):
        with self.connect() as connection:
            return ingest_job_source(connection, source)

    def make_source_key(self) -> str:
        source_key = f"test-{uuid.uuid4().hex[:12]}"
        self.source_keys.append(source_key)
        return source_key

    def tearDown(self) -> None:
        if not self.source_keys:
            return

        with self.connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    "DELETE FROM jobs WHERE source = ANY(%s)",
                    (self.source_keys,),
                )
                cursor.execute(
                    "DELETE FROM ingestion_runs WHERE source = ANY(%s)",
                    (self.source_keys,),
                )
                cursor.execute("SELECT refresh_skill_demand()")

    @staticmethod
    def make_posting(
        source_job_id: str,
        title: str = "Integration Test Engineer",
    ) -> JobPosting:
        return JobPosting(
            source_job_id=source_job_id,
            title=title,
            description="Synthetic posting used only in the isolated test database.",
        )

    def test_external_id_is_scoped_to_its_source(self) -> None:
        source_a_key = self.make_source_key()
        source_b_key = self.make_source_key()

        first = self.ingest(
            StaticJobSource(source_a_key, [self.make_posting("shared-id")])
        )
        second = self.ingest(
            StaticJobSource(source_b_key, [self.make_posting("shared-id")])
        )

        self.assertEqual(first.jobs_inserted, 1)
        self.assertEqual(second.jobs_inserted, 1)

        with self.connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    """
                    SELECT count(*)
                    FROM jobs
                    WHERE source IN (%s, %s) AND source_job_id = %s
                    """,
                    (source_a_key, source_b_key, "shared-id"),
                )
                self.assertEqual(cursor.fetchone()[0], 2)

    def test_replay_updates_the_existing_job(self) -> None:
        source_key = self.make_source_key()
        source = StaticJobSource(
            source_key,
            [self.make_posting("external-1", "Original title")],
        )

        first = self.ingest(source)
        source.jobs = [self.make_posting("external-1", "Updated title")]
        second = self.ingest(source)

        self.assertEqual(first.jobs_inserted, 1)
        self.assertEqual(second.jobs_inserted, 0)
        self.assertEqual(second.jobs_updated, 1)

        with self.connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    """
                    SELECT count(*), min(title)
                    FROM jobs
                    WHERE source = %s AND source_job_id = %s
                    """,
                    (source_key, "external-1"),
                )
                self.assertEqual(cursor.fetchone(), (1, "Updated title"))

    def test_empty_batch_records_success_with_zero_counts(self) -> None:
        source_key = self.make_source_key()
        result = self.ingest(StaticJobSource(source_key, []))

        self.assertEqual(result.jobs_seen, 0)
        self.assertEqual(result.jobs_inserted, 0)
        self.assertEqual(result.jobs_updated, 0)

        with self.connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    """
                    SELECT status, jobs_seen, jobs_inserted, jobs_updated
                    FROM ingestion_runs
                    WHERE ingestion_run_id = %s
                    """,
                    (result.ingestion_run_id,),
                )
                self.assertEqual(cursor.fetchone(), ("succeeded", 0, 0, 0))

    def test_fetch_failure_records_a_failed_run(self) -> None:
        source_key = self.make_source_key()

        with self.assertRaisesRegex(RuntimeError, "fixture fetch failed"):
            self.ingest(
                StaticJobSource(
                    source_key,
                    [],
                    error=RuntimeError("fixture fetch failed"),
                )
            )

        with self.connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    """
                    SELECT status, error_code
                    FROM ingestion_runs
                    WHERE source = %s
                    ORDER BY ingestion_run_id DESC
                    LIMIT 1
                    """,
                    (source_key,),
                )
                self.assertEqual(cursor.fetchone(), ("failed", "RuntimeError"))

    def test_fixture_jobs_do_not_change_market_demand(self) -> None:
        source_key = self.make_source_key()
        fixture_key = self.make_source_key()

        self.ingest(
            StaticJobSource(
                source_key,
                [self.make_posting("non-fixture-job")],
            )
        )

        with self.connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    "SELECT skill_id FROM skills WHERE canonical_name = %s",
                    ("Python",),
                )
                skill_id = cursor.fetchone()[0]
                cursor.execute(
                    "SELECT job_id FROM jobs WHERE source = %s",
                    (source_key,),
                )
                job_id = cursor.fetchone()[0]
                cursor.execute(
                    """
                    INSERT INTO job_skills (
                        job_id, skill_id, extraction_method
                    )
                    VALUES (%s, %s, %s)
                    """,
                    (job_id, skill_id, "integration-test"),
                )
                cursor.execute("SELECT refresh_skill_demand()")
                cursor.execute(
                    """
                    SELECT job_count, total_jobs, demand_score
                    FROM skill_demand
                    WHERE skill_id = %s
                    """,
                    (skill_id,),
                )
                demand_before_fixture = cursor.fetchone()

        self.ingest(
            StaticJobSource(
                fixture_key,
                [self.make_posting("fixture-job")],
                is_fixture=True,
            )
        )

        with self.connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    "SELECT job_id FROM jobs WHERE source = %s",
                    (fixture_key,),
                )
                fixture_job_id = cursor.fetchone()[0]
                cursor.execute(
                    """
                    INSERT INTO job_skills (
                        job_id, skill_id, extraction_method
                    )
                    VALUES (%s, %s, %s)
                    """,
                    (fixture_job_id, skill_id, "integration-test"),
                )
                cursor.execute("SELECT refresh_skill_demand()")
                cursor.execute(
                    """
                    SELECT job_count, total_jobs, demand_score
                    FROM skill_demand
                    WHERE skill_id = %s
                    """,
                    (skill_id,),
                )
                demand_after_fixture = cursor.fetchone()

        self.assertEqual(demand_after_fixture, demand_before_fixture)

    def test_candidate_observation_is_idempotent_per_job(self) -> None:
        source_key = self.make_source_key()
        candidate_term = f"Rust-{uuid.uuid4().hex}"
        self.ingest(
            StaticJobSource(
                source_key,
                [self.make_posting("candidate-observation-job")],
            )
        )

        with self.connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    "SELECT job_id FROM jobs WHERE source = %s",
                    (source_key,),
                )
                job_id = cursor.fetchone()[0]

            first_count = record_candidate_observations(
                connection,
                job_id,
                [candidate_term],
            )
            replay_count = record_candidate_observations(
                connection,
                job_id,
                [candidate_term, f" {candidate_term.upper()} "],
            )

            with connection.cursor() as cursor:
                cursor.execute(
                    """
                    SELECT candidate.status, queue.frequency_30d
                    FROM skill_candidates AS candidate
                    JOIN skill_candidate_review_queue AS queue
                      ON queue.candidate_id = candidate.candidate_id
                    WHERE lower(candidate.raw_term) = lower(%s)
                    """,
                    (candidate_term,),
                )
                candidate = cursor.fetchone()

        self.assertEqual(first_count, 1)
        self.assertEqual(replay_count, 0)
        self.assertEqual(candidate, ("pending", 1))

    def test_known_skill_is_not_staged_as_candidate(self) -> None:
        with self.connect() as connection:
            recorded = record_candidate_observations(
                connection,
                1,
                ["Python"],
            )

        self.assertEqual(recorded, 0)


if __name__ == "__main__":
    unittest.main()
