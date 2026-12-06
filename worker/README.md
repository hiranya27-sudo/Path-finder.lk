# Background workers

Phase 2 adds a Celery worker backed by Redis. The first task deliberately uses
fixture vacancies only; live collection stays disabled until an approved
vacancy source and access method are selected.

## Run locally

1. Apply migrations `001_initial_schema.sql` and
   `002_phase2_ingestion_review.sql`, then apply the taxonomy seed.
2. Set `POSTGRES_PASSWORD` in `.env`.
3. Start local services with `docker compose up -d --build`.
4. Run the fixture ingestion task:

   ```powershell
   docker compose exec worker celery -A career_worker.celery_app:app call `
     career_worker.tasks.ingest_fixture_jobs
   ```

Fixture rows are marked `is_fixture` and excluded from demand snapshots. The
task is idempotent by `(source, source_job_id)` and records an ingestion run.

## PostgreSQL integration tests

The database integration tests require a dedicated database named
`phase2_test`. They refuse to run against any other database. Create it once
and apply migrations `001` and `002`, followed by the taxonomy seed, before
running them. Do not point `TEST_DATABASE_URL` at your normal development or
production database.

```powershell
docker compose exec db createdb -U career_app phase2_test
Get-Content .\database\migrations\001_initial_schema.sql |
  docker compose exec -T db psql -U career_app -d phase2_test -v ON_ERROR_STOP=1
Get-Content .\database\migrations\002_phase2_ingestion_review.sql |
  docker compose exec -T db psql -U career_app -d phase2_test -v ON_ERROR_STOP=1
Get-Content .\database\seeds\001_initial_taxonomy.sql |
  docker compose exec -T db psql -U career_app -d phase2_test -v ON_ERROR_STOP=1
```

Skip the `createdb` command if the dedicated test database already exists.

For example, set the connection string in the current PowerShell session and
run the tests from the repository root:

```powershell
$env:TEST_DATABASE_URL = "host=127.0.0.1 port=5432 dbname=phase2_test user=career_app password=YOUR_LOCAL_PASSWORD"
python -m unittest tests.test_phase2_ingestion_db -v
```

These tests verify source-scoped external IDs, replay updates, empty batches,
failed-run auditing, and fixture exclusion from demand. Without
`TEST_DATABASE_URL`, the integration test class is skipped.
