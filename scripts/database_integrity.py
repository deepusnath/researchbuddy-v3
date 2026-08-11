#!/usr/bin/env python3
"""Create and compare privacy-safe database integrity manifests."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
from typing import Any

from app.db import all_rows, connect, one


TABLES = (
    "users",
    "sessions",
    "research_profiles",
    "projects",
    "opportunities",
    "shortlists",
    "agent_runs",
    "notifications",
    "literature_items",
    "literature_sources",
    "graph_nodes",
    "graph_edges",
    "calendar_events",
    "verification_history",
    "opportunity_deadline_reviews",
    "researcher_briefs",
    "auth_attempts",
)

INTEGRITY_QUERIES = {
    "projects": "SELECT id,user_id,evidence_status FROM projects ORDER BY id",
    "opportunities": """SELECT id,owner_user_id,official_url,source_type,source_label,source_hash,
        last_verified_at,verification_status,verification_note,source_classification,verification_final_url,
        deadline_candidate,deadline_candidate_confidence,deadline_candidate_evidence,deadline_review_state,discovered_by
        FROM opportunities ORDER BY id""",
    "literature_items": """SELECT id,user_id,project_id,provider,external_id,doi,evidence_status,source_payload
        FROM literature_items ORDER BY id""",
    "literature_sources": """SELECT id,literature_item_id,provider,external_id,doi,raw_payload,retrieved_at
        FROM literature_sources ORDER BY id""",
    "graph_edges": "SELECT id,user_id,source_node_id,target_node_id,relation,evidence FROM graph_edges ORDER BY id",
    "verification_history": """SELECT id,opportunity_id,user_id,checked_at,status,content_hash,deadline_present,http_status,note,
        requested_url,final_url,initial_domain,final_domain,domain_changed,redirect_chain,content_type,content_length,
        etag,last_modified,source_classification,deadline_candidates,extraction_evidence,extraction_confidence,review_state,error_code
        FROM verification_history ORDER BY id""",
    "opportunity_deadline_reviews": """SELECT id,user_id,opportunity_id,candidate_deadline,action,evidence,confidence,source_hash,final_url,source_classification,reviewed_at
        FROM opportunity_deadline_reviews ORDER BY id""",
}


def _canonical(value: Any) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), default=str).encode()


def build_manifest(database_url: str) -> dict[str, Any]:
    with connect(database_url) as conn:
        migration = one(conn, "SELECT MAX(version) AS version FROM schema_migrations")
        counts = {table: one(conn, f"SELECT COUNT(*) AS count FROM {table}")["count"] for table in TABLES}
        integrity_records = {name: all_rows(conn, query) for name, query in INTEGRITY_QUERIES.items()}
    return {
        "format_version": 1,
        "schema_version": int((migration or {}).get("version") or 0),
        "row_counts": counts,
        "integrity_sha256": hashlib.sha256(_canonical(integrity_records)).hexdigest(),
    }


def compare_manifests(expected: dict[str, Any], actual: dict[str, Any]) -> None:
    differences = {
        key: {"expected": expected.get(key), "actual": actual.get(key)}
        for key in ("format_version", "schema_version", "row_counts", "integrity_sha256")
        if expected.get(key) != actual.get(key)
    }
    if differences:
        raise RuntimeError(f"Database restore integrity mismatch: {json.dumps(differences, sort_keys=True)}")


def _database_url(env_name: str) -> str:
    value = os.getenv(env_name, "")
    if not value:
        raise RuntimeError(f"Required environment variable {env_name} is not set")
    return value


def main() -> None:
    parser = argparse.ArgumentParser()
    subparsers = parser.add_subparsers(dest="command", required=True)
    snapshot = subparsers.add_parser("snapshot")
    snapshot.add_argument("--database-url-env", required=True)
    snapshot.add_argument("--output", type=Path, required=True)
    compare = subparsers.add_parser("compare")
    compare.add_argument("--expected", type=Path, required=True)
    compare.add_argument("--database-url-env", required=True)
    args = parser.parse_args()

    if args.command == "snapshot":
        manifest = build_manifest(_database_url(args.database_url_env))
        args.output.write_text(json.dumps(manifest, sort_keys=True, indent=2) + "\n")
        print(f"Integrity manifest written: schema={manifest['schema_version']} digest={manifest['integrity_sha256']}")
        return

    expected = json.loads(args.expected.read_text())
    actual = build_manifest(_database_url(args.database_url_env))
    compare_manifests(expected, actual)
    print(f"Restore verified: schema={actual['schema_version']} digest={actual['integrity_sha256']}")


if __name__ == "__main__":
    main()
