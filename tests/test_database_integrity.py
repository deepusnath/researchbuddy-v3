import json

import pytest

from app.auth import now_iso
from app.db import connect, init_db
from scripts.database_integrity import build_manifest, compare_manifests


def test_integrity_manifest_detects_provenance_changes(tmp_path):
    url = f"sqlite:///{tmp_path / 'integrity.db'}"
    init_db(url)
    now = now_iso()
    with connect(url) as conn:
        user_id = conn.execute(
            "INSERT INTO users(name,email,password_hash,created_at) VALUES(?,?,?,?)",
            ("Integrity Researcher", "integrity@example.invalid", "test-only", now),
        ).lastrowid
        conn.execute("INSERT INTO research_profiles(user_id,updated_at) VALUES(?,?)", (user_id, now))
        conn.execute(
            "INSERT INTO projects(user_id,title,evidence_status,created_at,updated_at) VALUES(?,?,?,?,?)",
            (user_id, "Evidence-preserving project", "conceptual", now, now),
        )
        conn.commit()

    before = build_manifest(url)
    compare_manifests(before, json.loads(json.dumps(before)))

    with connect(url) as conn:
        conn.execute("UPDATE projects SET evidence_status='verified'")
        conn.commit()

    after = build_manifest(url)
    assert before["row_counts"] == after["row_counts"]
    with pytest.raises(RuntimeError, match="integrity_sha256"):
        compare_manifests(before, after)
