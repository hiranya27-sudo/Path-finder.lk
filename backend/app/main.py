from __future__ import annotations

import hmac
from typing import Annotated, Literal

import psycopg
from fastapi import Body, Depends, FastAPI, Header, HTTPException, Query, status
from psycopg.errors import UniqueViolation

from .database import get_connection, get_settings
from .models import (
    ApproveNewRequest,
    BulkSkillProficiencyRequest,
    CalibrationScaleResponse,
    CandidateQueueResponse,
    CandidateReviewRequest,
    MergeExistingRequest,
    ProfileCreate,
    ProfileItem,
    ProfileUpdate,
    SkillProficiencyItem,
    SkillProficiencyRequest,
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


CALIBRATION_LEVELS = [
    {
        "level": 0,
        "label": "No practical evidence",
        "description": "No practical use or self-assessed proficiency is reported.",
    },
    {
        "level": 1,
        "label": "Awareness",
        "description": "Basic familiarity or conceptual awareness.",
    },
    {
        "level": 2,
        "label": "Limited practical use",
        "description": "Uses the skill with guidance or limited autonomy.",
    },
    {
        "level": 3,
        "label": "Independent use",
        "description": "Uses the skill independently in practical tasks.",
    },
    {
        "level": 4,
        "label": "Advanced use",
        "description": "Uses the skill confidently across complex tasks.",
    },
    {
        "level": 5,
        "label": "Expert use",
        "description": "Demonstrates expert-level use and can guide others.",
    },
]


@app.get(
    "/calibration-scale",
    dependencies=[Depends(require_review_key)],
)
def get_calibration_scale() -> CalibrationScaleResponse:
    return CalibrationScaleResponse(
        status="proposed",
        levels=CALIBRATION_LEVELS,
    )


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


@app.post(
    "/profiles",
    dependencies=[Depends(require_review_key)],
)
def create_profile(
    profile: ProfileCreate,
    connection: Connection,
) -> ProfileItem:
    try:
        with connection.transaction():
            with connection.cursor() as cursor:
                cursor.execute(
                    """
                    INSERT INTO student_profiles (full_name, email, education_level)
                    VALUES (%s, %s, %s)
                    RETURNING user_id, full_name, email, education_level,created_at, updated_at
                    """,
                    (profile.full_name, profile.email, profile.education_level),
                )
                row = cursor.fetchone()
    except UniqueViolation as error:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="A profile with this email already exists",
        ) from error

    return ProfileItem(**row)


@app.get(
    "/profiles/{user_id}",
    dependencies=[Depends(require_review_key)],
)
def get_profile(
    user_id: int,
    connection: Connection,
) -> ProfileItem:
    with connection.cursor() as cursor:
        cursor.execute(
            """
            SELECT
                user_id,
                full_name,
                email,
                education_level,
                created_at,
                updated_at
            FROM student_profiles
            WHERE user_id = %s
            """,
            (user_id,),
        )
        row = cursor.fetchone()

    if row is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Student profile was not found",
        )

    return ProfileItem(**row)


@app.put(
    "/profiles/{user_id}",
    dependencies=[Depends(require_review_key)],
)
def update_profile(
    user_id: int,
    profile: ProfileUpdate,
    connection: Connection,
) -> ProfileItem:
    updates = profile.model_dump(exclude_unset=True)

    if not updates:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="At least one profile field is required",
        )

    allowed_columns = {
        "full_name": "full_name",
        "email": "email",
        "education_level": "education_level",
    }

    set_parts = []
    parameters: list[object] = []

    for field_name, column_name in allowed_columns.items():
        if field_name in updates:
            set_parts.append(f"{column_name} = %s")
            parameters.append(updates[field_name])

    set_parts.append("updated_at = now()")

    parameters.append(user_id)
    sql = f"""
        UPDATE student_profiles
        SET {", ".join(set_parts)}
        WHERE user_id = %s
        RETURNING
            user_id,
            full_name,
            email,
            education_level,
            created_at,
            updated_at
    """

    try:
        with connection.transaction():
            with connection.cursor() as cursor:
                cursor.execute(sql, tuple(parameters))
                row = cursor.fetchone()
    except UniqueViolation as error:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="A profile with this email already exists",
        ) from error

    if row is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Student profile was not found",
        )

    return ProfileItem(**row)


@app.get(
    "/profiles/{user_id}/skills",
    dependencies=[Depends(require_review_key)],
)
def list_profile_skills(
    user_id: int,
    connection: Connection,
) -> dict[str, object]:
    with connection.cursor() as cursor:
        cursor.execute(
            """
            SELECT
                student_skill.skill_id,
                skill.canonical_name,
                skill.domain_cluster,
                student_skill.proficiency_level,
                student_skill.assessed_at
            FROM student_skills AS student_skill
            JOIN skills AS skill
              ON skill.skill_id = student_skill.skill_id
            JOIN student_profiles AS profile
              ON profile.user_id = student_skill.user_id
            WHERE student_skill.user_id = %s
              AND student_skill.source = 'self_reported'
            ORDER BY lower(skill.canonical_name), skill.skill_id
            """,
            (user_id,),
        )
        rows = cursor.fetchall()

    if not rows:
        with connection.cursor() as cursor:
            cursor.execute(
                "SELECT 1 FROM student_profiles WHERE user_id = %s",
                (user_id,),
            )
            if cursor.fetchone() is None:
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail="Student profile was not found",
                )

    return {
        "user_id": user_id,
        "items": [SkillProficiencyItem(**row) for row in rows],
    }


@app.put(
    "/profiles/{user_id}/skills/{skill_id}",
    dependencies=[Depends(require_review_key)],
)
def set_profile_skill(
    user_id: int,
    skill_id: int,
    assessment: SkillProficiencyRequest,
    connection: Connection,
) -> SkillProficiencyItem:
    with connection.transaction():
        with connection.cursor() as cursor:
            cursor.execute(
                "SELECT 1 FROM student_profiles WHERE user_id = %s",
                (user_id,),
            )
            if cursor.fetchone() is None:
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail="Student profile was not found",
                )

            cursor.execute(
                """
                SELECT skill_id, canonical_name, domain_cluster
                FROM skills
                WHERE skill_id = %s
                """,
                (skill_id,),
            )
            skill = cursor.fetchone()
            if skill is None:
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail="Skill was not found",
                )

            cursor.execute(
                """
                INSERT INTO student_skills (
                    user_id,
                    skill_id,
                    proficiency_level,
                    source,
                    assessed_at
                )
                VALUES (%s, %s, %s, 'self_reported', now())
                ON CONFLICT (user_id, skill_id, source)
                DO UPDATE
                SET proficiency_level = EXCLUDED.proficiency_level,
                    assessed_at = now()
                RETURNING proficiency_level, assessed_at
                """,
                (
                    user_id,
                    skill_id,
                    assessment.proficiency_level,
                ),
            )
            updated = cursor.fetchone()

    return SkillProficiencyItem(
        skill_id=skill["skill_id"],
        canonical_name=skill["canonical_name"],
        domain_cluster=skill["domain_cluster"],
        proficiency_level=updated["proficiency_level"],
        assessed_at=updated["assessed_at"],
    )


@app.put(
    "/profiles/{user_id}/skills",
    dependencies=[Depends(require_review_key)],
)
def set_profile_skills_bulk(
    user_id: int,
    assessment: BulkSkillProficiencyRequest,
    connection: Connection,
) -> dict[str, object]:
    with connection.transaction():
        with connection.cursor() as cursor:
            cursor.execute(
                "SELECT 1 FROM student_profiles WHERE user_id = %s",
                (user_id,),
            )
            if cursor.fetchone() is None:
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail="Student profile was not found",
                )

            skill_ids = [item.skill_id for item in assessment.skills]

            cursor.execute(
                """
                SELECT skill_id
                FROM skills
                WHERE skill_id = ANY(%s)
                """,
                (skill_ids,),
            )
            found_ids = {row["skill_id"] for row in cursor.fetchall()}

            missing_ids = sorted(set(skill_ids) - found_ids)
            if missing_ids:
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail={
                        "message": "One or more skills were not found",
                        "skill_ids": missing_ids,
                    },
                )

            for item in assessment.skills:
                cursor.execute(
                    """
                    INSERT INTO student_skills (
                        user_id,
                        skill_id,
                        proficiency_level,
                        source,
                        assessed_at
                    )
                    VALUES (%s, %s, %s, 'self_reported', now())
                    ON CONFLICT (user_id, skill_id, source)
                    DO UPDATE
                    SET proficiency_level = EXCLUDED.proficiency_level,
                        assessed_at = now()
                    """,
                    (
                        user_id,
                        item.skill_id,
                        item.proficiency_level,
                    ),
                )

    return {
        "user_id": user_id,
        "updated": len(assessment.skills),
    }
