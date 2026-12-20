import os
from pathlib import Path

import psycopg

from career_worker.celery_app import app
from career_worker.ingestion import FixtureJobSource, ingest_job_source
from career_worker.extraction import SkillExtractor, load_skill_store
from career_worker.candidates import (
    load_candidate_nlp,
    propose_unknown_terms,
    record_candidate_observations,
)


def _database_connection() -> psycopg.Connection:
    required = ("POSTGRES_DB", "POSTGRES_USER", "POSTGRES_PASSWORD")
    missing = [key for key in required if not os.getenv(key)]
    if missing:
        raise RuntimeError(
            "Missing required database environment variables: " + ", ".join(missing)
        )
    return psycopg.connect(
        host=os.getenv("POSTGRES_HOST", "db"),
        port=os.getenv("POSTGRES_PORT", "5432"),
        dbname=os.environ["POSTGRES_DB"],
        user=os.environ["POSTGRES_USER"],
        password=os.environ["POSTGRES_PASSWORD"],
        connect_timeout=10,
    )


FIXTURE_SOURCE = FixtureJobSource(Path(__file__).parent / "fixtures" / "jobs.json")


@app.task(
    name="career_worker.tasks.ingest_fixture_jobs",
    autoretry_for=(psycopg.OperationalError,),
    retry_backoff=True,
    retry_kwargs={"max_retries": 3},
)
def ingest_fixture_jobs() -> dict[str, int | str]:
    with _database_connection() as connection:
        result = ingest_job_source(connection, FIXTURE_SOURCE)
    return {
        "source": result.source,
        "ingestion_run_id": result.ingestion_run_id,
        "jobs_seen": result.jobs_seen,
        "jobs_inserted": result.jobs_inserted,
        "jobs_updated": result.jobs_updated,
    }


_SKILL_EXTRACTION_METHOD = "skillstore_phrase_matcher_v1"


@app.task(
    name="career_worker.tasks.extract_job_skills",
    autoretry_for=(psycopg.OperationalError,),
    retry_backoff=True,
    retry_kwargs={"max_retries": 3},
)
def extract_job_skills() -> dict[str, int]:
    with _database_connection() as connection:
        skills = load_skill_store(connection)
        extractor = SkillExtractor(skills)
        candidate_nlp = load_candidate_nlp()

        with connection.cursor() as cursor:
            cursor.execute(
                """
                SELECT job_id, description, is_fixture
                FROM jobs
                WHERE expires_at IS NULL OR expires_at > now()
                ORDER BY job_id
                """
            )
            jobs = cursor.fetchall()

        matches_found = 0
        candidate_observations = 0

        with connection.cursor() as cursor:
            for job_id, description, is_fixture in jobs:
                matches = extractor.extract(description)

                # Replace only this task's previous results. Preserve evidence
                # created by any other extraction or review process.
                cursor.execute(
                    """
                    DELETE FROM job_skills
                    WHERE job_id = %s
                      AND extraction_method = %s
                    """,
                    (job_id, _SKILL_EXTRACTION_METHOD),
                )

                for match in matches:
                    cursor.execute(
                        """
                        INSERT INTO job_skills (
                            job_id,
                            skill_id,
                            evidence,
                            extraction_method,
                            confidence
                        )
                        VALUES (%s, %s, %s, %s, NULL)
                        ON CONFLICT (job_id, skill_id) DO NOTHING
                        """,
                        (
                            job_id,
                            match.skill_id,
                            match.matched_text,
                            _SKILL_EXTRACTION_METHOD,
                        ),
                    )
                    matches_found += 1

                if not is_fixture:
                    proposals = propose_unknown_terms(
                        description,
                        candidate_nlp,
                        skills,
                        matches,
                    )
                    candidate_observations += record_candidate_observations(
                        connection,
                        job_id,
                        proposals,
                    )

            cursor.execute("SELECT refresh_skill_demand()")

    return {
        "skills_loaded": len(skills),
        "jobs_processed": len(jobs),
        "matches_found": matches_found,
        "candidate_observations": candidate_observations,
    }
