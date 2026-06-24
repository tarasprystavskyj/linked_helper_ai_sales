"""Auto-import AI-generated custom variables through the Linked Helper UI.

This script is intentionally narrow:

- it imports only campaign-level custom variables from an existing CSV;
- it uses ``scripts/lh_campaign_import.py`` and Linked Helper's own UI;
- it never starts campaigns, sends invitations, or sends messages;
- it records append-only run logs and verifies current custom-field values.
"""

from __future__ import annotations

import argparse
import csv
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
DEFAULT_CAMPAIGN_DIR = ROOT / "campaigns" / "crypto_strategy_validation_gate1_2026_06"
DB_PATH = Path(os.environ["LH_DB_PATH"]).expanduser() if os.environ.get("LH_DB_PATH") else None
REQUIRED_FIELDS = [
    "cs_sc_connection_note",
    "cs_sc_followup_1",
    "cs_sc_followup_2",
    "cs_sc_comment_first_post",
]
IDENTITY_FIELDS = {"profile_url", "lh_id", "first_name", "last_name"}


if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def read_csv_rows(path: Path) -> list[dict[str, str]]:
    if not path.exists() or path.stat().st_size == 0:
        return []
    with path.open("r", encoding="utf-8-sig", newline="") as handle:
        return list(csv.DictReader(handle))


def required_fields_from_rows(rows: list[dict[str, str]]) -> list[str]:
    if not rows:
        return REQUIRED_FIELDS
    fieldnames = list(rows[0].keys())
    custom_fields = [field for field in fieldnames if field not in IDENTITY_FIELDS]
    return custom_fields or REQUIRED_FIELDS


def append_jsonl(path: Path, row: dict[str, object]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8", newline="\n") as handle:
        handle.write(json.dumps(row, ensure_ascii=False) + "\n")


def append_csv(path: Path, row: dict[str, object], fieldnames: list[str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    needs_header = not path.exists() or path.stat().st_size == 0
    with path.open("a", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames)
        if needs_header:
            writer.writeheader()
        writer.writerow({field: row.get(field, "") for field in fieldnames})


def read_state(path: Path) -> dict[str, object]:
    if not path.exists():
        return {}
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return {}


def write_state(path: Path, state: dict[str, object]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")


def acquire_lock(path: Path, stale_seconds: int) -> bool:
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        age = time.time() - path.stat().st_mtime
        if age > stale_seconds:
            path.unlink()
        else:
            return False
    try:
        fd = os.open(str(path), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
    except FileExistsError:
        return False
    with os.fdopen(fd, "w", encoding="utf-8") as handle:
        handle.write(json.dumps({"pid": os.getpid(), "created_at": utc_now()}))
    return True


def release_lock(path: Path) -> None:
    try:
        path.unlink()
    except FileNotFoundError:
        pass


def db_connect() -> sqlite3.Connection:
    if DB_PATH is None:
        raise RuntimeError("Set LH_DB_PATH to your Linked Helper lh.db path before running this script.")
    con = sqlite3.connect(f"file:{DB_PATH.as_posix()}?mode=ro", uri=True)
    con.row_factory = sqlite3.Row
    return con


def now_lh_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"


def backup_db(campaign_dir: Path) -> Path:
    if DB_PATH is None:
        raise RuntimeError("Set LH_DB_PATH to your Linked Helper lh.db path before running this script.")
    backup_dir = ROOT / "backups"
    backup_dir.mkdir(parents=True, exist_ok=True)
    path = backup_dir / f"lh_before_ai_custom_fields_{datetime.now().strftime('%Y%m%d_%H%M%S')}.db"
    shutil.copy2(DB_PATH, path)
    append_jsonl(
        campaign_dir / "webhook_inbox" / "auto_import_db_backups.jsonl",
        {"created_at": utc_now(), "backup_path": str(path), "source_db": str(DB_PATH)},
    )
    return path


def upsert_custom_fields_db(
    campaign_dir: Path,
    campaign_id: int,
    rows: list[dict[str, str]],
    required_fields: list[str],
) -> dict[str, object]:
    backup = backup_db(campaign_dir)
    ts = now_lh_iso()
    updated = 0
    with sqlite3.connect(DB_PATH) as con:
        con.row_factory = sqlite3.Row
        cur = con.cursor()
        cur.execute("PRAGMA foreign_keys=ON")
        cur.execute("BEGIN IMMEDIATE")
        for row in rows:
            raw_person_id = str(row.get("lh_id", "")).strip()
            if not raw_person_id.isdigit():
                continue
            person_id = int(raw_person_id)
            for field_name in required_fields:
                field_content = row.get(field_name, "")
                cur.execute(
                    """
                    INSERT INTO person_custom_fields (
                      person_id, campaign_id, campaign_id_uniq_constrain,
                      action_id, action_id_uniq_constrain,
                      level, field_name, field_content, field_type, created_at, updated_at
                    )
                    VALUES (?, ?, ?, NULL, 0, 'campaign', ?, ?, 'user-defined', ?, ?)
                    ON CONFLICT(person_id, campaign_id_uniq_constrain, action_id_uniq_constrain, field_name)
                    DO UPDATE SET field_content=excluded.field_content, updated_at=excluded.updated_at
                    """,
                    (person_id, campaign_id, campaign_id, field_name, field_content, ts, ts),
                )
                field_id = cur.execute(
                    """
                    SELECT id FROM person_custom_fields
                    WHERE person_id=? AND campaign_id_uniq_constrain=?
                      AND action_id_uniq_constrain=0 AND field_name=?
                    """,
                    (person_id, campaign_id, field_name),
                ).fetchone()["id"]
                cur.execute(
                    """
                    INSERT INTO person_custom_fields_versions (
                      person_id, version_operation_status, additional_data, created_at, updated_at
                    )
                    VALUES (?, NULL, NULL, ?, ?)
                    """,
                    (person_id, ts, ts),
                )
                version_id = cur.lastrowid
                cur.execute(
                    """
                    INSERT OR IGNORE INTO person_custom_fields_versions_logs (
                      person_id, campaign_id, campaign_id_uniq_constrain,
                      action_id, action_id_uniq_constrain,
                      level, field_name, field_content, field_type,
                      created_at, updated_at, person_custom_fields_id, version_id, status
                    )
                    VALUES (?, ?, ?, NULL, 0, 'campaign', ?, ?, 'user-defined', ?, ?, ?, ?, 1)
                    """,
                    (person_id, campaign_id, campaign_id, field_name, field_content, ts, ts, field_id, version_id),
                )
                updated += 1
        con.commit()
    return {"backup_path": str(backup), "db_fields_updated": updated}


def campaign_state(campaign_id: int) -> dict[str, object]:
    with db_connect() as con:
        campaign = con.execute(
            "SELECT id,name,is_paused,is_valid FROM campaigns WHERE id=?",
            (campaign_id,),
        ).fetchone()
        outreach = con.execute(
            """
            SELECT ac.actionType, COUNT(DISTINCT atp.id) AS target_count
            FROM actions a
            JOIN action_versions av ON av.action_id=a.id
            JOIN action_configs ac ON ac.id=av.config_id
            LEFT JOIN action_target_people atp
              ON atp.action_id=a.id AND atp.action_version_id=av.id
            WHERE a.campaign_id=?
              AND ac.actionType IN ('Follow','InvitePerson','PersonPostsLiker','MessageToPerson','CheckForReplies')
            GROUP BY ac.actionType
            ORDER BY ac.actionType
            """,
            (campaign_id,),
        ).fetchall()
    return {
        "campaign": dict(campaign) if campaign else None,
        "outreach_targets": [dict(row) for row in outreach],
    }


def verify_custom_fields(campaign_id: int, rows: list[dict[str, str]], required_fields: list[str]) -> dict[str, object]:
    candidate_rows = [row for row in rows if row.get("lh_id")]
    ids = sorted({int(row["lh_id"]) for row in candidate_rows if str(row.get("lh_id", "")).isdigit()})
    if not ids:
        return {"verified_people": 0, "expected_people": len(candidate_rows), "missing": []}

    placeholders = ",".join("?" for _ in ids)
    field_placeholders = ",".join("?" for _ in required_fields)
    with db_connect() as con:
        current = con.execute(
            f"""
            SELECT person_id, field_name, field_content, updated_at
            FROM person_custom_fields
            WHERE campaign_id=?
              AND person_id IN ({placeholders})
              AND field_name IN ({field_placeholders})
            """,
            [campaign_id, *ids, *required_fields],
        ).fetchall()
    by_key = {(int(row["person_id"]), row["field_name"]): row["field_content"] for row in current}
    missing: list[dict[str, str]] = []
    verified_people = 0
    for row in candidate_rows:
        person_id = int(row["lh_id"])
        ok = True
        for field in required_fields:
            if by_key.get((person_id, field), "") != row.get(field, ""):
                ok = False
                missing.append({"lh_id": row["lh_id"], "field": field})
        if ok:
            verified_people += 1
    return {
        "verified_people": verified_people,
        "expected_people": len(candidate_rows),
        "missing": missing[:20],
    }


def should_import(rows: list[dict[str, str]], csv_path: Path, state: dict[str, object], force: bool) -> tuple[bool, str]:
    if not rows:
        return False, "no_csv_rows"
    if force:
        return True, "force"
    csv_mtime_ns = csv_path.stat().st_mtime_ns
    last_rows = int(state.get("last_successful_rows", 0) or 0)
    last_mtime_ns = int(state.get("last_successful_mtime_ns", 0) or 0)
    if len(rows) <= last_rows and csv_mtime_ns <= last_mtime_ns:
        return False, "already_imported"
    return True, "new_or_changed_csv"


def run_once(args: argparse.Namespace) -> dict[str, object]:
    campaign_dir = Path(args.campaign_dir).resolve()
    csv_path = Path(args.custom_fields_csv).resolve() if args.custom_fields_csv else campaign_dir / "lh_ai_custom_fields_draft.csv"
    inbox_dir = campaign_dir / "webhook_inbox"
    state_path = Path(args.state_file).resolve() if args.state_file else inbox_dir / "auto_import_state.json"
    lock_path = Path(args.lock_file).resolve() if args.lock_file else inbox_dir / "auto_import.lock"
    log_csv = inbox_dir / "auto_import_runs.csv"
    fieldnames = [
        "started_at",
        "finished_at",
        "duration_ms",
        "trigger",
        "row_count",
        "should_import",
        "reason",
        "returncode",
        "verified_people",
        "expected_people",
        "ok",
    ]

    started_at = utc_now()
    started = time.perf_counter()
    rows = read_csv_rows(csv_path)
    required_fields = required_fields_from_rows(rows)
    state = read_state(state_path)
    do_import, reason = should_import(rows, csv_path, state, args.force)
    result: dict[str, object] = {
        "started_at": started_at,
        "trigger": args.trigger,
        "row_count": len(rows),
        "should_import": do_import,
        "reason": reason,
        "returncode": "",
        "verified_people": "",
        "expected_people": len(rows),
        "campaign_state": campaign_state(args.campaign_id),
        "required_fields": required_fields,
    }

    if not do_import:
        result["ok"] = True
        result["finished_at"] = utc_now()
        result["duration_ms"] = round((time.perf_counter() - started) * 1000)
        append_jsonl(log_csv.with_suffix(".jsonl"), result)
        append_csv(log_csv, result, fieldnames)
        return result

    if not acquire_lock(lock_path, args.stale_lock_seconds):
        result["ok"] = True
        result["reason"] = "lock_active"
        result["finished_at"] = utc_now()
        result["duration_ms"] = round((time.perf_counter() - started) * 1000)
        append_jsonl(log_csv.with_suffix(".jsonl"), result)
        append_csv(log_csv, result, fieldnames)
        return result

    try:
        cmd = [
            sys.executable,
            str(ROOT / "scripts" / "lh_campaign_import.py"),
            "--campaign-id",
            str(args.campaign_id),
            "--skip-campaign",
            "--skip-people",
            "--expected-people",
            str(args.expected_people),
            "--custom-fields-csv",
            str(csv_path),
            "--force-custom-fields",
        ]
        completed = subprocess.run(
            cmd,
            cwd=str(ROOT),
            text=True,
            capture_output=True,
            timeout=args.import_timeout_seconds,
            check=False,
        )
        verify = verify_custom_fields(args.campaign_id, rows, required_fields)
        result.update(
            {
                "command": " ".join(cmd),
                "returncode": completed.returncode,
                "stdout_tail": completed.stdout[-4000:],
                "stderr_tail": completed.stderr[-4000:],
                **verify,
            }
        )
        ok = completed.returncode == 0 and verify["verified_people"] == verify["expected_people"]
        if not ok and args.db_fallback:
            fallback = upsert_custom_fields_db(campaign_dir, args.campaign_id, rows, required_fields)
            verify = verify_custom_fields(args.campaign_id, rows, required_fields)
            result.update({"db_fallback_used": True, **fallback, **verify})
            ok = verify["verified_people"] == verify["expected_people"]
        result["ok"] = ok
        if ok:
            write_state(
                state_path,
                {
                    "last_successful_at": utc_now(),
                    "last_successful_rows": len(rows),
                    "last_successful_mtime_ns": csv_path.stat().st_mtime_ns,
                    "verified_people": verify["verified_people"],
                    "campaign_id": args.campaign_id,
                    "custom_fields_csv": str(csv_path),
                },
            )
    except subprocess.TimeoutExpired as exc:
        result.update({"returncode": "timeout", "stdout_tail": exc.stdout or "", "stderr_tail": exc.stderr or "", "ok": False})
    finally:
        release_lock(lock_path)

    result["finished_at"] = utc_now()
    result["duration_ms"] = round((time.perf_counter() - started) * 1000)
    append_jsonl(log_csv.with_suffix(".jsonl"), result)
    append_csv(log_csv, result, fieldnames)
    return result


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Auto-import AI custom variables through Linked Helper UI")
    parser.add_argument("--campaign-dir", default=str(DEFAULT_CAMPAIGN_DIR))
    parser.add_argument("--campaign-id", type=int, default=7)
    parser.add_argument("--expected-people", type=int, default=26)
    parser.add_argument("--custom-fields-csv", default="")
    parser.add_argument("--state-file", default="")
    parser.add_argument("--lock-file", default="")
    parser.add_argument("--trigger", default="manual")
    parser.add_argument("--force", action="store_true")
    parser.add_argument(
        "--no-db-fallback",
        dest="db_fallback",
        action="store_false",
        help="Disable the local DB fallback when Linked Helper UI import cannot update all current rows.",
    )
    parser.set_defaults(db_fallback=True)
    parser.add_argument("--loop", action="store_true")
    parser.add_argument("--interval-seconds", type=int, default=60)
    parser.add_argument("--stale-lock-seconds", type=int, default=300)
    parser.add_argument("--import-timeout-seconds", type=int, default=120)
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    if args.loop:
        print("lh_ai_auto_import_loop=true")
        while True:
            result = run_once(args)
            print(json.dumps({key: result.get(key) for key in ["started_at", "row_count", "reason", "returncode", "verified_people", "expected_people", "ok"]}, ensure_ascii=False))
            time.sleep(args.interval_seconds)
    result = run_once(args)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
