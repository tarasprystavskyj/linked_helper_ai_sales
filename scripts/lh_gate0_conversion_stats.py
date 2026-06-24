#!/usr/bin/env python3
"""Collect Linked Helper gate-0 friend-request acceptance stats.

Gate 0 is defined as: a lead accepts the LinkedIn connection request.

The script opens Linked Helper's SQLite database in read-only mode and writes
local analytics snapshots. It deliberately keeps outputs under analytics/,
which is git-ignored in this repository.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import os
import re
import sqlite3
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterable
from urllib.parse import parse_qs, unquote, urlparse


DEFAULT_DB = (
    Path(os.environ.get("APPDATA", ""))
    / "linked-helper"
    / "Partitions"
    / "linked-helper-account-515027-main"
    / "lh.db"
)


PROFILE_RE = re.compile(r"/in/([^/?#]+)", re.IGNORECASE)
MINI_URN_RE = re.compile(r"ACoA[A-Za-z0-9_-]+")


@dataclass
class ManualAcceptance:
    profile_key: str
    profile_key_sha256_12: str
    person_id: int | None
    matched_campaign_ids: list[int]


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def pct(num: int, den: int) -> float | None:
    if den <= 0:
        return None
    return round((num / den) * 100, 2)


def normalize_profile_key(value: str) -> str | None:
    value = (value or "").strip()
    if not value:
        return None

    parsed = urlparse(value)
    if parsed.scheme and parsed.netloc:
        match = PROFILE_RE.search(parsed.path)
        if match:
            return unquote(match.group(1))
        query = parse_qs(parsed.query)
        urns = query.get("miniProfileUrn") or query.get("profileUrn") or []
        for urn in urns:
            found = MINI_URN_RE.search(unquote(urn))
            if found:
                return found.group(0)

    found = MINI_URN_RE.search(value)
    if found:
        return found.group(0)
    return value


def read_manual_values(args: argparse.Namespace) -> list[str]:
    values: list[str] = []
    values.extend(args.accepted_url or [])
    if args.accepted_url_file:
        path = Path(args.accepted_url_file)
        for line in path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line and not line.startswith("#"):
                values.append(line)
    return values


def connect_readonly(db_path: Path) -> sqlite3.Connection:
    uri = f"file:{db_path}?mode=ro"
    con = sqlite3.connect(uri, uri=True)
    con.row_factory = sqlite3.Row
    return con


def get_campaigns(con: sqlite3.Connection, requested_ids: list[int] | None) -> list[sqlite3.Row]:
    if requested_ids:
        placeholders = ",".join("?" for _ in requested_ids)
        return list(
            con.execute(
                f"""
                select id, name, is_paused, is_valid, is_hidden, created_at
                from campaigns
                where id in ({placeholders})
                order by id
                """,
                requested_ids,
            )
        )
    return list(
        con.execute(
            """
            select distinct c.id, c.name, c.is_paused, c.is_valid, c.is_hidden, c.created_at
            from campaigns c
            join actions a on a.campaign_id = c.id
            join action_versions av on av.action_id = a.id
            join action_configs ac on ac.id = av.config_id
            where c.is_hidden = 0
              and ac.actionType = 'InvitePerson'
            order by c.id
            """
        )
    )


def action_ids_by_type(con: sqlite3.Connection, campaign_id: int) -> dict[str, list[int]]:
    rows = con.execute(
        """
        select distinct a.id as action_id, ac.actionType as action_type
        from actions a
        join action_versions av on av.action_id = a.id
        join action_configs ac on ac.id = av.config_id
        where a.campaign_id = ?
        order by a.id
        """,
        (campaign_id,),
    )
    out: dict[str, list[int]] = {}
    for row in rows:
        out.setdefault(row["action_type"], []).append(row["action_id"])
    return out


def distinct_target_people(con: sqlite3.Connection, action_ids: Iterable[int]) -> set[int]:
    ids = list(action_ids)
    if not ids:
        return set()
    placeholders = ",".join("?" for _ in ids)
    rows = con.execute(
        f"""
        select distinct person_id
        from action_target_people
        where action_id in ({placeholders})
        """,
        ids,
    )
    return {int(r["person_id"]) for r in rows}


def distinct_history_people(
    con: sqlite3.Connection,
    campaign_id: int,
    action_ids: Iterable[int],
    statuses: Iterable[int] | None = None,
) -> set[int]:
    ids = list(action_ids)
    if not ids:
        return set()
    params: list[int] = [campaign_id, *ids]
    action_ph = ",".join("?" for _ in ids)
    status_clause = ""
    if statuses is not None:
        status_list = list(statuses)
        status_clause = f" and result_status in ({','.join('?' for _ in status_list)})"
        params.extend(status_list)
    rows = con.execute(
        f"""
        select distinct person_id
        from person_in_campaigns_history
        where campaign_id = ?
          and action_id in ({action_ph})
          {status_clause}
        """,
        params,
    )
    return {int(r["person_id"]) for r in rows}


def result_breakdown(
    con: sqlite3.Connection, campaign_id: int, action_ids: Iterable[int]
) -> list[dict[str, object]]:
    ids = list(action_ids)
    if not ids:
        return []
    placeholders = ",".join("?" for _ in ids)
    rows = con.execute(
        f"""
        select result_status, result_code, result_data_message, count(*) as count
        from person_in_campaigns_history
        where campaign_id = ?
          and action_id in ({placeholders})
        group by result_status, result_code, result_data_message
        order by result_status, result_code, result_data_message
        """,
        [campaign_id, *ids],
    )
    return [dict(r) for r in rows]


def person_id_for_profile_key(con: sqlite3.Connection, key: str) -> int | None:
    row = con.execute(
        """
        select pe.person_id
        from person_external_ids pe
        left join person_external_id_identifiers pei on pei.person_external_id = pe.id
        where pe.external_id = ?
           or pei.hash = ?
           or pei.auth_token = ?
        order by pe.person_id
        limit 1
        """,
        (key, key, key),
    ).fetchone()
    return int(row["person_id"]) if row else None


def campaign_person_universe(con: sqlite3.Connection, campaign_id: int) -> set[int]:
    target_rows = con.execute(
        """
        select distinct atp.person_id
        from action_target_people atp
        join actions a on a.id = atp.action_id
        where a.campaign_id = ?
        """,
        (campaign_id,),
    )
    hist_rows = con.execute(
        """
        select distinct person_id
        from person_in_campaigns_history
        where campaign_id = ?
        """,
        (campaign_id,),
    )
    return {int(r["person_id"]) for r in target_rows} | {int(r["person_id"]) for r in hist_rows}


def build_manual_acceptances(
    con: sqlite3.Connection, values: list[str], campaign_universes: dict[int, set[int]]
) -> list[ManualAcceptance]:
    seen: set[str] = set()
    out: list[ManualAcceptance] = []
    for raw in values:
        key = normalize_profile_key(raw)
        if not key or key in seen:
            continue
        seen.add(key)
        person_id = person_id_for_profile_key(con, key)
        matched = []
        if person_id is not None:
            matched = [
                cid
                for cid, universe in campaign_universes.items()
                if person_id in universe
            ]
        out.append(
            ManualAcceptance(
                profile_key=key,
                profile_key_sha256_12=hashlib.sha256(key.encode("utf-8")).hexdigest()[:12],
                person_id=person_id,
                matched_campaign_ids=matched,
            )
        )
    return out


def write_json(path: Path, payload: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")


def append_history_csv(path: Path, rows: list[dict[str, object]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fieldnames = [
        "snapshot_utc",
        "campaign_id",
        "campaign_name",
        "lead_targets",
        "invite_targets",
        "invite_success",
        "invite_pending",
        "accepted_filter_success",
        "accepted_manual_matched",
        "accepted_union",
        "gate0_filter_pct_of_invite_success",
        "gate0_manual_pct_of_invite_success",
        "gate0_union_pct_of_invite_success",
    ]
    exists = path.exists()
    with path.open("a", encoding="utf-8", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=fieldnames)
        if not exists:
            writer.writeheader()
        for row in rows:
            writer.writerow({key: row.get(key) for key in fieldnames})


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", default=str(DEFAULT_DB), help="Path to Linked Helper lh.db")
    parser.add_argument("--campaign-id", type=int, action="append", dest="campaign_ids")
    parser.add_argument("--accepted-url", action="append", help="Accepted LinkedIn profile URL or profile key")
    parser.add_argument("--accepted-url-file", help="Text file with one accepted profile URL/key per line")
    parser.add_argument("--out-dir", default="analytics/gate0")
    parser.add_argument(
        "--redact-manual-keys",
        action="store_true",
        help="Do not write raw normalized profile keys into the JSON snapshot.",
    )
    args = parser.parse_args()

    db_path = Path(args.db)
    out_dir = Path(args.out_dir)
    snapshot_utc = utc_now_iso()
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")

    with connect_readonly(db_path) as con:
        campaigns = get_campaigns(con, args.campaign_ids)
        campaign_universes = {
            int(c["id"]): campaign_person_universe(con, int(c["id"])) for c in campaigns
        }
        manual_acceptances = build_manual_acceptances(
            con, read_manual_values(args), campaign_universes
        )

        campaign_rows: list[dict[str, object]] = []
        for campaign in campaigns:
            cid = int(campaign["id"])
            action_map = action_ids_by_type(con, cid)
            lead_targets = distinct_target_people(con, action_map.get("VisitAndExtract", []))
            invite_targets = distinct_target_people(con, action_map.get("InvitePerson", []))
            invite_success = distinct_history_people(
                con, cid, action_map.get("InvitePerson", []), [1]
            )
            invite_pending = distinct_history_people(
                con, cid, action_map.get("InvitePerson", []), [-999]
            )
            accepted_filter = distinct_history_people(
                con, cid, action_map.get("FilterContactsOutOfMyNetwork", []), [1]
            )
            manual_for_campaign = {
                ma.person_id
                for ma in manual_acceptances
                if ma.person_id is not None and cid in ma.matched_campaign_ids
            }
            accepted_union = accepted_filter | manual_for_campaign
            den = len(invite_success)

            row = {
                "snapshot_utc": snapshot_utc,
                "campaign_id": cid,
                "campaign_name": campaign["name"],
                "is_paused": campaign["is_paused"],
                "is_valid": campaign["is_valid"],
                "lead_targets": len(lead_targets),
                "invite_targets": len(invite_targets),
                "invite_success": den,
                "invite_pending": len(invite_pending),
                "accepted_filter_success": len(accepted_filter),
                "accepted_manual_matched": len(manual_for_campaign),
                "accepted_union": len(accepted_union),
                "gate0_filter_pct_of_invite_success": pct(len(accepted_filter), den),
                "gate0_manual_pct_of_invite_success": pct(len(manual_for_campaign), den),
                "gate0_union_pct_of_invite_success": pct(len(accepted_union), den),
                "invite_result_breakdown": result_breakdown(
                    con, cid, action_map.get("InvitePerson", [])
                ),
                "acceptance_filter_result_breakdown": result_breakdown(
                    con, cid, action_map.get("FilterContactsOutOfMyNetwork", [])
                ),
            }
            campaign_rows.append(row)

    manual_payload = [asdict(ma) for ma in manual_acceptances]
    if args.redact_manual_keys:
        for item in manual_payload:
            item.pop("profile_key", None)

    payload = {
        "snapshot_utc": snapshot_utc,
        "db_path": str(db_path),
        "definition": {
            "gate0": "lead accepted the LinkedIn connection request",
            "filter_success_source": "Linked Helper FilterContactsOutOfMyNetwork result_status=1",
            "manual_source": "accepted profile URLs/keys supplied by operator",
        },
        "manual_acceptances": manual_payload,
        "campaigns": campaign_rows,
    }

    snapshot_path = out_dir / f"gate0_conversion_{stamp}.json"
    latest_path = out_dir / "latest.json"
    history_path = out_dir / "gate0_conversion_history.csv"
    write_json(snapshot_path, payload)
    write_json(latest_path, payload)
    append_history_csv(history_path, campaign_rows)

    print(f"Wrote {snapshot_path}")
    print(f"Wrote {latest_path}")
    print(f"Appended {history_path}")
    for row in campaign_rows:
        print(
            f"campaign {row['campaign_id']} {row['campaign_name']!r}: "
            f"invite_success={row['invite_success']} "
            f"accepted_union={row['accepted_union']} "
            f"gate0={row['gate0_union_pct_of_invite_success']}%"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
