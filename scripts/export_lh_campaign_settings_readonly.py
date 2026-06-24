"""Export Linked Helper campaign settings from local lh.db.

This mirrors the campaign-settings CSV format used by Linked Helper uploads:
one row per campaign, action settings only, no people/leads export. It reads the
database in SQLite read-only mode and writes a local sample CSV.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import os
import sqlite3
from pathlib import Path


DB_PATH = Path(os.environ["LH_DB_PATH"]).expanduser() if os.environ.get("LH_DB_PATH") else None

ALLOWED_TO_MODIFY_PREFIXES = [
    "campaign_name",
    "campaign_description",
    "action_name",
    "action_description",
    "add_tags_successful",
    "add_tags_replied",
    "remove_tags_successful",
    "remove_tags_replied",
]


def md5_text(value: str) -> str:
    return hashlib.md5(value.encode("utf-8")).hexdigest()


def row_checksum(row: dict[str, str], headers: list[str]) -> str:
    values = []
    for header in headers:
        value = row.get(header)
        if value is None:
            values.append("")
        elif isinstance(value, str):
            values.append(value.replace("\r\n", " ").replace("\r", " ").replace("\n", " "))
        else:
            values.append(str(value))
    return md5_text("_lh_".join(values))


def campaign_row_checksum(row: dict[str, str], headers: list[str]) -> str:
    filtered = [
        header
        for header in headers
        if not any(header.startswith(prefix) for prefix in ALLOWED_TO_MODIFY_PREFIXES)
    ]
    return row_checksum(row, filtered)


def get_campaign(con: sqlite3.Connection, campaign_id: int) -> sqlite3.Row:
    row = con.execute("SELECT * FROM campaigns WHERE id=?", (campaign_id,)).fetchone()
    if row is None:
        raise RuntimeError(f"Campaign not found: {campaign_id}")
    return row


def get_actions(con: sqlite3.Connection, campaign_id: int) -> list[sqlite3.Row]:
    return con.execute(
        """
        WITH latest_av AS (
            SELECT action_id, MAX(id) AS av_id
            FROM action_versions
            GROUP BY action_id
        )
        SELECT
            cva.id AS order_id,
            a.id AS action_id,
            a.name AS action_name,
            a.description AS action_description,
            ac.actionType AS action_type,
            ac.actionSettings AS action_settings,
            ac.coolDown AS cool_down,
            ac.maxActionResultsPerIteration AS max_results,
            ac.override_platform AS override_platform
        FROM campaign_last_versions clv
        JOIN campaign_version_actions cva ON cva.version_id = clv.version_id
        JOIN actions a ON a.id = cva.action_id
        JOIN latest_av lav ON lav.action_id = a.id
        JOIN action_versions av ON av.id = lav.av_id
        JOIN action_configs ac ON ac.id = av.config_id
        WHERE clv.campaign_id = ?
        ORDER BY cva.id
        """,
        (campaign_id,),
    ).fetchall()


def build_headers(actions_count: int) -> list[str]:
    headers = ["campaign_id", "campaign_type", "campaign_name", "campaign_description"]
    for index in range(1, actions_count + 1):
        headers += [
            f"action_type_{index}",
            f"action_name_{index}",
            f"action_description_{index}",
            f"action_settings_{index}",
            f"action_cool_down_{index}",
            f"action_max_action_results_per_iteration_{index}",
            f"action_override_platform_{index}",
        ]
    return headers


def build_row(campaign: sqlite3.Row, actions: list[sqlite3.Row], headers: list[str]) -> dict[str, str]:
    row = {header: "" for header in headers}
    row["campaign_id"] = str(campaign["id"])
    row["campaign_type"] = "People" if campaign["type"] == 1 else "Organizations"
    row["campaign_name"] = campaign["name"] or ""
    row["campaign_description"] = campaign["description"] or ""
    for index, action in enumerate(actions, 1):
        row[f"action_type_{index}"] = action["action_type"] or ""
        row[f"action_name_{index}"] = action["action_name"] or ""
        row[f"action_description_{index}"] = action["action_description"] or ""
        row[f"action_settings_{index}"] = action["action_settings"] or ""
        row[f"action_cool_down_{index}"] = str(action["cool_down"])
        row[f"action_max_action_results_per_iteration_{index}"] = str(action["max_results"])
        row[f"action_override_platform_{index}"] = action["override_platform"] or ""
    return row


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--campaign-id", type=int, required=True)
    parser.add_argument("--out", required=True)
    args = parser.parse_args()

    if DB_PATH is None:
        raise RuntimeError("Set LH_DB_PATH to your Linked Helper lh.db path before running this script.")
    con = sqlite3.connect(f"file:{DB_PATH}?mode=ro", uri=True)
    con.row_factory = sqlite3.Row
    campaign = get_campaign(con, args.campaign_id)
    actions = get_actions(con, args.campaign_id)
    headers = build_headers(len(actions))
    checksum_header = md5_text("_lh_".join(headers))
    full_headers = headers + [checksum_header]
    row = build_row(campaign, actions, headers)
    row[checksum_header] = campaign_row_checksum(row, headers)
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    with out.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=full_headers)
        writer.writeheader()
        writer.writerow(row)
    print(f"exported_campaign_id={args.campaign_id}")
    print(f"actions={len(actions)}")
    print(f"out={out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
