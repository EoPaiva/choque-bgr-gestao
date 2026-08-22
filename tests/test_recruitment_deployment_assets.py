from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def test_recruitment_rls_is_default_deny_for_every_sensitive_table() -> None:
    sql = (ROOT / "deploy" / "supabase" / "recruitment_rls.sql").read_text(encoding="utf-8")
    for table in (
        "recruitment_applications",
        "recruitment_application_questions",
        "recruitment_integrity_events",
        "recruitment_internal_notes",
        "recruitment_notification_outbox",
        "recruitment_questions",
    ):
        assert f"'{table}'" in sql
    assert "force row level security" in sql.lower()
    assert "revoke all on table" in sql.lower()
    assert "create policy" not in sql.lower()
