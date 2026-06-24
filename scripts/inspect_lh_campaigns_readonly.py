"""Read-only Linked Helper campaign inventory.

This script intentionally reports only campaign-level metadata and aggregate
counts. It must not print lead names, profile URLs, emails, phones, message
text, cookies, tokens, or browser storage values.
"""

from __future__ import annotations

import json
import os
import sqlite3
from pathlib import Path


DB_PATH = Path(os.environ["LH_DB_PATH"]).expanduser() if os.environ.get("LH_DB_PATH") else None


def rows_as_dicts(cursor: sqlite3.Cursor, sql: str) -> list[dict[str, object]]:
    cursor.execute(sql)
    names = [col[0] for col in cursor.description]
    return [dict(zip(names, row)) for row in cursor.fetchall()]


def main() -> int:
    if DB_PATH is None:
        print(json.dumps({"error": "LH_DB_PATH is not set"}, indent=2))
        return 1
    if not DB_PATH.exists():
        print(json.dumps({"error": "lh.db not found", "path": str(DB_PATH)}, indent=2))
        return 1

    db_uri = f"file:{DB_PATH.as_posix()}?mode=ro"
    con = sqlite3.connect(db_uri, uri=True)
    cur = con.cursor()

    campaigns = rows_as_dicts(
        cur,
        """
        SELECT
          c.id,
          c.uuid,
          c.name,
          c.type,
          c.is_paused,
          c.is_archived,
          c.is_valid,
          c.is_hidden,
          c.li_account_id,
          c.created_at,
          COUNT(DISTINCT a.id) AS action_count,
          COUNT(DISTINCT cv.id) AS version_count,
          COUNT(DISTINCT pich.id) AS people_history_count
        FROM campaigns c
        LEFT JOIN actions a ON a.campaign_id = c.id
        LEFT JOIN campaign_versions cv ON cv.campaign_id = c.id
        LEFT JOIN person_in_campaigns_history pich ON pich.campaign_id = c.id
        GROUP BY c.id
        ORDER BY c.id
        """,
    )

    actions = rows_as_dicts(
        cur,
        """
        SELECT
          a.id,
          a.campaign_id,
          a.name,
          a.startAt,
          latest.version_id AS latest_action_version_id,
          ac.actionType,
          ac.isDraft,
          COUNT(DISTINCT atp.id) AS target_count
        FROM actions a
        LEFT JOIN (
          SELECT action_id, MAX(id) AS version_id
          FROM action_versions
          GROUP BY action_id
        ) latest ON latest.action_id = a.id
        LEFT JOIN action_versions av ON av.id = latest.version_id
        LEFT JOIN action_configs ac ON ac.id = av.config_id
        LEFT JOIN action_target_people atp
          ON atp.action_id = a.id AND atp.action_version_id = av.id
        GROUP BY a.id, latest.version_id, ac.id
        ORDER BY a.campaign_id, a.id
        """,
    )

    limits = rows_as_dicts(
        cur,
        """
        SELECT
          lt.type AS limit_type,
          lp.period,
          lp.max_credits,
          lp.is_deleted,
          lp.read_only,
          lp.license_feature_set
        FROM limit_type_period_max_credits lp
        LEFT JOIN limit_types lt ON lt.id = lp.limit_type_id
        WHERE lp.is_deleted = 0
        ORDER BY lt.type, lp.period
        """,
    )

    tasks = rows_as_dicts(
        cur,
        """
        SELECT id, type, status, start_at, li_account_id, created_at, updated_at
        FROM tasks
        ORDER BY id
        """,
    )

    print(
        json.dumps(
            {
                "mode": "read_only_safe_metadata",
                "db_path": str(DB_PATH),
                "campaigns": campaigns,
                "actions": actions,
                "limits": limits,
                "tasks": tasks,
                "redaction": "No lead rows, profile URLs, contact fields, message text, cookies, tokens, or browser storage values are printed.",
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    con.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
