import os
import unittest
from unittest.mock import patch

from pydantic import ValidationError

from backend.app.config import load_settings
from backend.app.main import app
from backend.app.models import (
    ApproveNewRequest,
    MergeExistingRequest,
    RejectRequest,
)


class ReviewApiContractTests(unittest.TestCase):
    def test_load_settings_rejects_missing_configuration(self) -> None:
        with patch.dict(os.environ, {}, clear=True):
            with self.assertRaisesRegex(
                RuntimeError,
                "Missing required backend environment variables",
            ):
                load_settings()

    def test_load_settings_accepts_minimum_local_configuration(self) -> None:
        environment = {
            "POSTGRES_DB": "phase2_test",
            "POSTGRES_USER": "career_app",
            "POSTGRES_PASSWORD": "local-password",
            "POSTGRES_HOST": "db",
            "POSTGRES_PORT": "5432",
            "REVIEW_API_KEY": "local-review-key-123",
            "REVIEWER_REF": "local-taxonomy-reviewer",
        }
        with patch.dict(os.environ, environment, clear=True):
            settings = load_settings()

        self.assertEqual(settings.postgres_db, "phase2_test")
        self.assertEqual(settings.reviewer_ref, "local-taxonomy-reviewer")

    def test_review_request_models_validate_action_payloads(self) -> None:
        approved = ApproveNewRequest(
            action="approve_new",
            canonical_name="Rust",
            domain_cluster="Programming",
        )
        merged = MergeExistingRequest(
            action="merge_existing",
            target_skill_id=7,
        )
        rejected = RejectRequest(action="reject")

        self.assertEqual(approved.canonical_name, "Rust")
        self.assertEqual(merged.target_skill_id, 7)
        self.assertEqual(rejected.action, "reject")

        with self.assertRaises(ValidationError):
            MergeExistingRequest(action="merge_existing", target_skill_id=0)

    def test_app_exposes_review_and_health_routes(self) -> None:
        paths = {route.path for route in app.routes}

        self.assertIn("/health", paths)
        self.assertIn("/admin/skills", paths)
        self.assertIn("/admin/skill-candidates", paths)
        self.assertIn(
            "/admin/skill-candidates/{candidate_id}/reviews",
            paths,
        )


if __name__ == "__main__":
    unittest.main()
