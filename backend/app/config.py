from __future__ import annotations

import os
from dataclasses import dataclass


@dataclass(frozen=True)
class Settings:
    postgres_db: str
    postgres_user: str
    postgres_password: str
    postgres_host: str
    postgres_port: int
    review_api_key: str
    reviewer_ref: str


def load_settings() -> Settings:
    required = (
        "POSTGRES_DB",
        "POSTGRES_USER",
        "POSTGRES_PASSWORD",
        "REVIEW_API_KEY",
        "REVIEWER_REF",
    )
    missing = [name for name in required if not os.getenv(name)]
    if missing:
        raise RuntimeError(
            "Missing required backend environment variables: " + ", ".join(missing)
        )

    api_key = os.environ["REVIEW_API_KEY"].strip()
    reviewer_ref = os.environ["REVIEWER_REF"].strip()
    if len(api_key) < 16:
        raise RuntimeError("REVIEW_API_KEY must contain at least 16 characters")
    if len(reviewer_ref) < 2:
        raise RuntimeError("REVIEWER_REF must contain at least 2 characters")

    try:
        postgres_port = int(os.getenv("POSTGRES_PORT", "5432"))
    except ValueError as error:
        raise RuntimeError("POSTGRES_PORT must be an integer") from error

    if not 1 <= postgres_port <= 65535:
        raise RuntimeError("POSTGRES_PORT must be between 1 and 65535")

    return Settings(
        postgres_db=os.environ["POSTGRES_DB"].strip(),
        postgres_user=os.environ["POSTGRES_USER"].strip(),
        postgres_password=os.environ["POSTGRES_PASSWORD"],
        postgres_host=os.getenv("POSTGRES_HOST", "127.0.0.1").strip(),
        postgres_port=postgres_port,
        review_api_key=api_key,
        reviewer_ref=reviewer_ref,
    )
