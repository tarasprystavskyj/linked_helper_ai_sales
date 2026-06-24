"""Local receiver for Linked Helper's Send person to webhook action.

The server stores webhook payloads as local JSONL, maintains a normalized
enrichment CSV, and runs the draft-only AI action scaffold. It never writes
Linked Helper's DB and never starts or sends a campaign.
"""

from __future__ import annotations

import argparse
import csv
import json
import subprocess
import sys
import time
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any


ROOT = Path(__file__).resolve().parents[1]
DEFAULT_CAMPAIGN_DIR = ROOT / "campaigns" / "crypto_strategy_validation_gate1_2026_06"
DEFAULT_CONFIG = DEFAULT_CAMPAIGN_DIR / "ai_plugin_config.example.json"
DEFAULT_INBOX = DEFAULT_CAMPAIGN_DIR / "webhook_inbox"
ENRICHMENT_HEADERS = [
    "received_at",
    "profile_url",
    "lh_id",
    "first_name",
    "last_name",
    "full_name",
    "headline",
    "company",
    "position",
    "about",
    "recent_posts",
    "activity_notes",
    "interests",
    "hook",
]


if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")


def clean(value: object) -> str:
    if value is None:
        return ""
    if isinstance(value, (dict, list)):
        return json.dumps(value, ensure_ascii=False, separators=(",", ":"))
    return " ".join(str(value).replace("\xa0", " ").split()).strip()


def find_first(payload: dict[str, Any], keys: list[str]) -> str:
    for key in keys:
        if key in payload and clean(payload[key]):
            return clean(payload[key])
    for value in payload.values():
        if isinstance(value, dict):
            found = find_first(value, keys)
            if found:
                return found
    return ""


def normalize_payload(payload: dict[str, Any]) -> dict[str, str]:
    profile_url = find_first(payload, ["profile_url", "profileUrl", "url", "linkedin_url", "linkedinUrl"])
    first_name = find_first(payload, ["first_name", "firstName", "First Name"])
    last_name = find_first(payload, ["last_name", "lastName", "Last Name"])
    full_name = find_first(payload, ["full_name", "fullName", "Full Name", "name"])
    headline = find_first(payload, ["headline", "occupation", "title"])
    company = find_first(payload, ["company", "current_company", "currentCompany"])
    position = find_first(payload, ["position", "current_position", "currentPosition", "role"])

    activity = find_first(payload, ["activity_notes", "activity", "recent_activity"])
    recent_posts = find_first(payload, ["recent_posts", "posts", "articles"])
    about = find_first(payload, ["about", "summary", "description"])
    interests = find_first(payload, ["interests", "skills", "topics"])

    hook_parts = [part for part in [headline, position, company, activity[:220], recent_posts[:220]] if part]
    return {
        "received_at": datetime.now(timezone.utc).isoformat(),
        "profile_url": profile_url,
        "lh_id": find_first(payload, ["lh_id", "lhId", "id"]),
        "first_name": first_name,
        "last_name": last_name,
        "full_name": full_name,
        "headline": headline,
        "company": company,
        "position": position,
        "about": about,
        "recent_posts": recent_posts,
        "activity_notes": activity,
        "interests": interests,
        "hook": " | ".join(hook_parts),
    }


def append_jsonl(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8", newline="\n") as handle:
        handle.write(json.dumps(payload, ensure_ascii=False) + "\n")


def append_csv(path: Path, row: dict[str, str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    needs_header = not path.exists() or path.stat().st_size == 0
    with path.open("a", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=ENRICHMENT_HEADERS)
        if needs_header:
            writer.writeheader()
        writer.writerow({header: row.get(header, "") for header in ENRICHMENT_HEADERS})


def count_csv_rows(path: Path) -> int:
    if not path.exists() or path.stat().st_size == 0:
        return 0
    with path.open("r", encoding="utf-8", newline="") as handle:
        return max(sum(1 for _ in handle) - 1, 0)


def append_analyzer_stats(path: Path, row: dict[str, object]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    jsonl_path = path.with_suffix(".jsonl")
    append_jsonl(jsonl_path, row)

    needs_header = not path.exists() or path.stat().st_size == 0
    fieldnames = [
        "started_at",
        "finished_at",
        "duration_ms",
        "returncode",
        "enrichment_rows",
        "custom_fields_csv",
        "prompt_bundle_jsonl",
        "ok",
    ]
    with path.open("a", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames)
        if needs_header:
            writer.writeheader()
        writer.writerow({field: row.get(field, "") for field in fieldnames})


def run_analyzer(campaign_dir: Path, config: Path, enrichment_csv: Path) -> int:
    cmd = [
        sys.executable,
        str(ROOT / "scripts" / "lh_ai_action_plugin.py"),
        "analyze-content",
        "--campaign-dir",
        str(campaign_dir),
        "--config",
        str(config),
        "--enrichment-csv",
        str(enrichment_csv),
    ]
    started_at = datetime.now(timezone.utc)
    started = time.perf_counter()
    completed = subprocess.run(cmd, cwd=str(ROOT), text=True, capture_output=True, check=False)
    duration_ms = round((time.perf_counter() - started) * 1000)
    finished_at = datetime.now(timezone.utc)
    log_path = campaign_dir / "webhook_inbox" / "last_analyzer_run.log"
    log_path.write_text(
        "command=" + " ".join(cmd) + "\n"
        + f"started_at={started_at.isoformat()}\n"
        + f"finished_at={finished_at.isoformat()}\n"
        + f"duration_ms={duration_ms}\n"
        + f"returncode={completed.returncode}\n"
        + "stdout=\n" + completed.stdout + "\n"
        + "stderr=\n" + completed.stderr + "\n",
        encoding="utf-8",
    )
    append_analyzer_stats(
        campaign_dir / "webhook_inbox" / "analyzer_runs.csv",
        {
            "started_at": started_at.isoformat(),
            "finished_at": finished_at.isoformat(),
            "duration_ms": duration_ms,
            "returncode": completed.returncode,
            "enrichment_rows": count_csv_rows(enrichment_csv),
            "custom_fields_csv": str(campaign_dir / "lh_ai_custom_fields_draft.csv"),
            "prompt_bundle_jsonl": str(campaign_dir / "lh_ai_prompt_bundle.jsonl"),
            "ok": completed.returncode == 0,
        },
    )
    return completed.returncode


def launch_auto_import(campaign_dir: Path, campaign_id: int, expected_people: int, trigger: str) -> bool:
    cmd = [
        sys.executable,
        str(ROOT / "scripts" / "lh_ai_custom_fields_auto_import.py"),
        "--campaign-dir",
        str(campaign_dir),
        "--campaign-id",
        str(campaign_id),
        "--expected-people",
        str(expected_people),
        "--trigger",
        trigger,
    ]
    subprocess.Popen(
        cmd,
        cwd=str(ROOT),
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        close_fds=True,
    )
    return True


class Handler(BaseHTTPRequestHandler):
    server_version = "LHAIWebhook/0.1"

    def _send_json(self, status: int, payload: dict[str, Any]) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self) -> None:
        if self.path.rstrip("/") == "/health":
            self._send_json(200, {"ok": True, "do_not_send": True})
            return
        self._send_json(404, {"ok": False, "error": "not_found"})

    def do_POST(self) -> None:
        if self.path.split("?", 1)[0].rstrip("/") != "/lh/person":
            self._send_json(404, {"ok": False, "error": "not_found"})
            return

        length = int(self.headers.get("Content-Length", "0") or "0")
        raw = self.rfile.read(length)
        try:
            payload = json.loads(raw.decode("utf-8"))
        except Exception as exc:
            self._send_json(400, {"ok": False, "error": f"invalid_json: {exc}"})
            return
        if not isinstance(payload, dict):
            self._send_json(400, {"ok": False, "error": "payload_must_be_object"})
            return

        server = self.server
        assert isinstance(server, AIWebhookServer)
        event = {
            "received_at": datetime.now(timezone.utc).isoformat(),
            "path": self.path,
            "payload": payload,
        }
        append_jsonl(server.events_jsonl, event)
        append_csv(server.enrichment_csv, normalize_payload(payload))
        analyzer_returncode = 0
        auto_import_started = False
        if server.run_analyzer:
            analyzer_returncode = run_analyzer(server.campaign_dir, server.config, server.enrichment_csv)
        if analyzer_returncode == 0 and server.auto_import_custom_fields:
            auto_import_started = launch_auto_import(
                server.campaign_dir,
                server.auto_import_campaign_id,
                server.auto_import_expected_people,
                "webhook",
            )

        self._send_json(
            200,
            {
                "ok": analyzer_returncode == 0,
                "draft_only": True,
                "events_jsonl": str(server.events_jsonl),
                "enrichment_csv": str(server.enrichment_csv),
                "custom_fields_csv": str(server.campaign_dir / "lh_ai_custom_fields_draft.csv"),
                "analyzer_returncode": analyzer_returncode,
                "auto_import_started": auto_import_started,
            },
        )

    def log_message(self, format: str, *args: object) -> None:
        sys.stderr.write("%s - %s\n" % (self.address_string(), format % args))


class AIWebhookServer(ThreadingHTTPServer):
    def __init__(
        self,
        server_address: tuple[str, int],
        RequestHandlerClass: type[BaseHTTPRequestHandler],
        campaign_dir: Path,
        config: Path,
        inbox_dir: Path,
        run_analyzer: bool,
        auto_import_custom_fields: bool,
        auto_import_campaign_id: int,
        auto_import_expected_people: int,
    ):
        super().__init__(server_address, RequestHandlerClass)
        self.campaign_dir = campaign_dir
        self.config = config
        self.inbox_dir = inbox_dir
        self.run_analyzer = run_analyzer
        self.auto_import_custom_fields = auto_import_custom_fields
        self.auto_import_campaign_id = auto_import_campaign_id
        self.auto_import_expected_people = auto_import_expected_people
        self.events_jsonl = inbox_dir / "person_events.jsonl"
        self.enrichment_csv = inbox_dir / "lead_content_enrichment_from_webhook.csv"


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Local draft-only Linked Helper AI webhook receiver")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8787)
    parser.add_argument("--campaign-dir", default=str(DEFAULT_CAMPAIGN_DIR))
    parser.add_argument("--config", default=str(DEFAULT_CONFIG))
    parser.add_argument("--inbox-dir", default=str(DEFAULT_INBOX))
    parser.add_argument("--no-run-analyzer", action="store_true")
    parser.add_argument("--auto-import-custom-fields", action="store_true")
    parser.add_argument("--auto-import-campaign-id", type=int, default=7)
    parser.add_argument("--auto-import-expected-people", type=int, default=26)
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    campaign_dir = Path(args.campaign_dir).resolve()
    config = Path(args.config).resolve()
    inbox_dir = Path(args.inbox_dir).resolve()
    inbox_dir.mkdir(parents=True, exist_ok=True)

    if not config.exists():
        raise RuntimeError(f"Config not found: {config}")

    server = AIWebhookServer(
        (args.host, args.port),
        Handler,
        campaign_dir=campaign_dir,
        config=config,
        inbox_dir=inbox_dir,
        run_analyzer=not args.no_run_analyzer,
        auto_import_custom_fields=args.auto_import_custom_fields,
        auto_import_campaign_id=args.auto_import_campaign_id,
        auto_import_expected_people=args.auto_import_expected_people,
    )
    print(f"listening=http://{args.host}:{args.port}/lh/person")
    print(f"health=http://{args.host}:{args.port}/health")
    print(f"events_jsonl={server.events_jsonl}")
    print(f"enrichment_csv={server.enrichment_csv}")
    print(f"auto_import_custom_fields={server.auto_import_custom_fields}")
    print("draft_only=true")
    server.serve_forever()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
