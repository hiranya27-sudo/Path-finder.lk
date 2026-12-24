from __future__ import annotations

import hmac
from typing import Annotated, Literal

import psycopg
from fastapi import Body, Depends, FastAPI, Header, HTTPException, Query, status
from psycopg.errors import UniqueViolation

from .database import get_connection, get_settings
from .models import (
    ApproveNewRequest,
    CandidateQueueResponse,
    CandidateReviewRequest,
    MergeExistingRequest,
)


app = FastAPI(
    title="Path-finder.lk Local Review API",
    version="0.1.0",
    docs_url="/docs",
    redoc_url=None,
)


def require_review_key(
    x_api_key: Annotated[str | None, Header(alias="X-API-Key")] = None,
) -> None:
    settings = get_settings()
    if x_api_key is None or not hmac.compare_digest(
        x_api_key,
        settings.review_api_key,
    ):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Valid X-API-Key is required",
        )


Connection = Annotated[psycopg.Connection, Depends(get_connection)]
ReviewAuthentication = Annotated[None, Depends(require_review_key)]


@app.get("/health")
def health() -> dict[str, str]:
    get_settings()
    return {"status": "ok"}


@app.get(
    "/admin/skills",
    dependencies=[Depends(require_review_key)],
)
def list_skills(
    connection: Connection,
    limit: Annotated[int, Query(ge=1, le=200)] = 100,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> dict[str, object]:
    with connection.cursor() as cursor:
        cursor.execute(
            """
            SELECT skill_id, canonical_name, domain_cluster
            FROM skills
            ORDER BY lower(canonical_name), skill_id
            LIMIT %s OFFSET %s
            """,
            (limit, offset),
        )
        items = cursor.fetchall()
    return {"items": items, "limit": limit, "offset": offset}


@app.get(
    "/admin/skill-candidates",
    dependencies=[Depends(require_review_key)],
)
def list_candidates(
    connection: Connection,
    candidate_status: Annotated[
        Literal["pending", "approved", "rejected", "merged", "all"],
        Query(alias="status"),
    ] = "pending",
    limit: Annotated[int, Query(ge=1, le=100)] = 25,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> CandidateQueueResponse:
    with connection.cursor() as cursor:
        cursor.execute(
            """
            SELECT
                candidate_id,
                raw_term,
                status,
                canonical_skill_id,
                first_seen_at,
                last_seen_at,
                frequency_30d,
                meets_review_threshold
            FROM skill_candidate_review_queue
            WHERE %s = 'all' OR status = %s
            ORDER BY meets_review_threshold DESC,
                     frequency_30d DESC,
                     lower(raw_term),
                     candidate_id
            LIMIT %s OFFSET %s
            """,
            (candidate_status, candidate_status, limit, offset),
        )
        items = cursor.fetchall()
    return CandidateQueueResponse(
        items=items,
        limit=limit,
        offset=offset,
    )


@app.post(
    "/admin/skill-candidates/{candidate_id}/reviews",
    dependencies=[Depends(require_review_key)],
)
def review_candidate(
    candidate_id: int,
    review: Annotated[CandidateReviewRequest, Body(discriminator="action")],
    connection: Connection,
) -> dict[str, object]:
    settings = get_settings()

    with connection.transaction():
        with connection.cursor() as cursor:
            cursor.execute(
                """
                SELECT candidate_id, raw_term, status, canonical_skill_id
                FROM skill_candidates
                WHERE candidate_id = %s
                FOR UPDATE
                """,
                (candidate_id,),
            )
            candidate = cursor.fetchone()

            if candidate is None:
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail="Skill candidate was not found",
                )
            if candidate["status"] != "pending":
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail="Skill candidate has already been reviewed",
                )

            if isinstance(review, ApproveNewRequest):
                canonical_name = " ".join(review.canonical_name.split())
                domain_cluster = " ".join(review.domain_cluster.split())

                cursor.execute(
                    """
                    SELECT skill_id
                    FROM skills
                    WHERE lower(canonical_name) = lower(%s)
                    """,
                    (canonical_name,),
                )
                if cursor.fetchone() is not None:
                    raise HTTPException(
                        status_code=status.HTTP_409_CONFLICT,
                        detail="A canonical skill with this name already exists",
                    )

                cursor.execute(
                    """
                    SELECT skill_id
                    FROM skills
                    WHERE lower(canonical_name) = lower(%s)
                    UNION ALL
                    SELECT skill_id
                    FROM skill_aliases
                    WHERE lower(raw_term) = lower(%s)
                    """,
                    (candidate["raw_term"], candidate["raw_term"]),
                )
                if cursor.fetchone() is not None:
                    raise HTTPException(
                        status_code=status.HTTP_409_CONFLICT,
                        detail="The candidate term is already mapped",
                    )

                try:
                    cursor.execute(
                        """
                        INSERT INTO skills (canonical_name, domain_cluster)
                        VALUES (%s, %s)
                        RETURNING skill_id
                        """,
                        (canonical_name, domain_cluster),
                    )
                    target_skill_id = cursor.fetchone()["skill_id"]
                except UniqueViolation as error:
                    raise HTTPException(
                        status_code=status.HTTP_409_CONFLICT,
                        detail="The canonical skill name conflicts with an existing skill",
                    ) from error

                cursor.execute(
                    """
                    INSERT INTO skill_aliases (raw_term, skill_id)
                    VALUES (%s, %s)
                    """,
                    (candidate["raw_term"], target_skill_id),
                )
                cursor.execute(
                    """
                    UPDATE skill_candidates
                    SET status = 'approved',
                        canonical_skill_id = %s,
                        reviewed_at = now(),
                        last_seen_at = now()
                    WHERE candidate_id = %s
                    """,
                    (target_skill_id, candidate_id),
                )
                audit_action = "approved"

            elif isinstance(review, MergeExistingRequest):
                cursor.execute(
                    """
                    SELECT skill_id
                    FROM skills
                    WHERE skill_id = %s
                    """,
                    (review.target_skill_id,),
                )
                if cursor.fetchone() is None:
                    raise HTTPException(
                        status_code=status.HTTP_404_NOT_FOUND,
                        detail="Target skill was not found",
                    )

                cursor.execute(
                    """
                    SELECT skill_id
                    FROM skill_aliases
                    WHERE lower(raw_term) = lower(%s)
                    UNION ALL
                    SELECT skill_id
                    FROM skills
                    WHERE lower(canonical_name) = lower(%s)
                    """,
                    (candidate["raw_term"], candidate["raw_term"]),
                )
                mapped = cursor.fetchone()
                if mapped is not None and mapped["skill_id"] != review.target_skill_id:
                    raise HTTPException(
                        status_code=status.HTTP_409_CONFLICT,
                        detail="The candidate term maps to another skill",
                    )

                cursor.execute(
                    """
                    INSERT INTO skill_aliases (raw_term, skill_id)
                    VALUES (%s, %s)
                    ON CONFLICT (lower(raw_term)) DO NOTHING
                    """,
                    (candidate["raw_term"], review.target_skill_id),
                )
                cursor.execute(
                    """
                    UPDATE skill_candidates
                    SET status = 'merged',
                        canonical_skill_id = %s,
                        reviewed_at = now(),
                        last_seen_at = now()
                    WHERE candidate_id = %s
                    """,
                    (review.target_skill_id, candidate_id),
                )
                target_skill_id = review.target_skill_id
                audit_action = "merged"

            else:
                cursor.execute(
                    """
                    UPDATE skill_candidates
                    SET status = 'rejected',
                        canonical_skill_id = NULL,
                        reviewed_at = now(),
                        last_seen_at = now()
                    WHERE candidate_id = %s
                    """,
                    (candidate_id,),
                )
                target_skill_id = None
                audit_action = "rejected"

            cursor.execute(
                """
                INSERT INTO skill_candidate_reviews (
                    candidate_id,
                    action,
                    reviewer_ref,
                    target_skill_id,
                    notes
                )
                VALUES (%s, %s, %s, %s, %s)
                """,
                (
                    candidate_id,
                    audit_action,
                    settings.reviewer_ref,
                    target_skill_id,
                    review.notes,
                ),
            )

    return {
        "candidate_id": candidate_id,
 "action": audit_action,
        "target_skill_id": target_skill_id,
        "reviewer_ref": settings.reviewer_ref,
    }
