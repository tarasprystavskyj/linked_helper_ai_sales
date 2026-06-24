"""Prepare a Linked Helper campaign export/build bundle.

This is the safe "export" entrypoint for the Linked Helper outreach pipeline.
It can:

- export a source campaign settings CSV from the local Linked Helper DB
  in read-only mode;
- optionally export visible Sales Navigator list rows through the browser UI;
- rebuild local lead/message/import artifacts;
- run a draft-only personalization pass from an approved local enrichment CSV.

It does not start campaigns, send messages, read cookies, read browser storage,
or patch Linked Helper's database.
"""

from __future__ import annotations

import argparse
import csv
import json
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
DEFAULT_CAMPAIGN_DIR = ROOT / "campaigns" / "crypto_strategy_validation_gate1_2026_06"
DEFAULT_EXPORT_DIR = ROOT / "exports"


if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")


@dataclass(frozen=True)
class PipelinePaths:
    campaign_dir: Path
    enrichment_csv: Path
    agent_draft_csv: Path
    agent_custom_fields_csv: Path
    agent_prompt_jsonl: Path


def clean(value: object) -> str:
    return " ".join(str(value or "").replace("\xa0", " ").split()).strip()


def run_command(cmd: list[str], *, dry_run: bool) -> None:
    printable = " ".join(cmd)
    if dry_run:
        print(f"DRY_RUN command: {printable}")
        return
    print(f"RUN command: {printable}")
    subprocess.run(cmd, cwd=ROOT, check=True)


def read_csv(path: Path) -> list[dict[str, str]]:
    if not path.exists():
        return []
    with path.open("r", encoding="utf-8-sig", newline="") as handle:
        return list(csv.DictReader(handle))


def write_csv(path: Path, rows: list[dict[str, str]], headers: list[str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=headers)
        writer.writeheader()
        writer.writerows(rows)


class DraftPersonalizationAgent:
    """Small deterministic draft agent for campaign custom-variable copy.

    The agent only uses local CSV input. For post/content-aware copy, provide an
    enrichment CSV with profile_url plus any of:
    recent_posts, activity_notes, about, interests, hook.
    """

    def __init__(self, paths: PipelinePaths, *, backend: str = "deterministic", codex_command: str = ""):
        self.paths = paths
        self.backend = backend
        self.codex_command = codex_command

    def run(self) -> tuple[Path, Path, int]:
        workbook_path = self.paths.campaign_dir / "personalized_message_workbook_all_crypto_unique_26.csv"
        workbook_rows = read_csv(workbook_path)
        if not workbook_rows:
            raise RuntimeError(f"Workbook not found or empty: {workbook_path}")

        enrichment_rows = read_csv(self.paths.enrichment_csv)
        enrichment_by_url = {
            clean(row.get("profile_url")).rstrip("/").casefold(): row
            for row in enrichment_rows
            if clean(row.get("profile_url"))
        }

        output_rows: list[dict[str, str]] = []
        for row in workbook_rows:
            profile_url = clean(row.get("profile_url")).rstrip("/").casefold()
            enrichment = enrichment_by_url.get(profile_url, {})
            output_rows.append(self.personalize_row(row, enrichment))

        self.write_prompt_bundle(output_rows, enrichment_by_url)
        if self.backend == "codex-command":
            self.run_codex_command()

        headers = list(output_rows[0].keys())
        write_csv(self.paths.agent_draft_csv, output_rows, headers)
        self.write_custom_fields(output_rows)
        return self.paths.agent_draft_csv, self.paths.agent_custom_fields_csv, len(output_rows)

    def write_prompt_bundle(
        self,
        rows: list[dict[str, str]],
        enrichment_by_url: dict[str, dict[str, str]],
    ) -> None:
        self.paths.agent_prompt_jsonl.parent.mkdir(parents=True, exist_ok=True)
        with self.paths.agent_prompt_jsonl.open("w", encoding="utf-8", newline="\n") as handle:
            for row in rows:
                profile_url = clean(row.get("profile_url")).rstrip("/").casefold()
                payload = {
                    "task": "draft_linkedin_custom_variables",
                    "safety": {
                        "mode": "draft_only",
                        "do_not_send": True,
                        "do_not_claim_guaranteed_returns": True,
                        "output_must_be_csv_fields_only": True,
                    },
                    "model_hint": "GPT-5.3-Codex-Spark",
                    "lead": {
                        "lh_id": row.get("person_id", ""),
                        "first_name": row.get("first_name", ""),
                        "last_name": row.get("last_name", ""),
                        "position": row.get("position", ""),
                        "company": row.get("company", ""),
                        "segment": row.get("segment", ""),
                        "angle": row.get("angle", ""),
                    },
                    "product": {
                        "name": "crypto futures strategy validation platform",
                        "goal": "get a reply and expert reaction, not sell aggressively",
                        "value": "strategy discovery, backtests, live/paper validation, and risk review",
                    },
                    "enrichment": enrichment_by_url.get(profile_url, {}),
                    "current_copy": {
                        "connection_note": row.get("connection_note", ""),
                        "follow_up_1": row.get("follow_up_1", ""),
                        "follow_up_2": row.get("follow_up_2", ""),
                    },
                    "expected_fields": [
                        "cs_sc_connection_note",
                        "cs_sc_followup_1",
                        "cs_sc_followup_2",
                        "cs_sc_comment_first_post",
                    ],
                }
                handle.write(json.dumps(payload, ensure_ascii=False) + "\n")

    def run_codex_command(self) -> None:
        if not self.codex_command:
            print("codex_command_backend_requested_but_no_command=true")
            print(f"agent_prompt_bundle={self.paths.agent_prompt_jsonl}")
            return
        cmd = self.codex_command.format(
            input=str(self.paths.agent_prompt_jsonl),
            output=str(self.paths.agent_draft_csv),
            custom_fields=str(self.paths.agent_custom_fields_csv),
        )
        print(f"RUN codex_personalizer_command={cmd}")
        subprocess.run(cmd, cwd=ROOT, check=True, shell=True)

    def hook_from_enrichment(self, enrichment: dict[str, str]) -> str:
        explicit = clean(enrichment.get("hook"))
        if explicit:
            return explicit
        text = " ".join(
            clean(enrichment.get(key))
            for key in ["recent_posts", "activity_notes", "about", "interests"]
        ).strip().casefold()
        if not text:
            return ""
        if "market making" in text or "liquidity" in text:
            return "I noticed your recent market-structure / liquidity angle."
        if "backtest" in text or "research" in text or "signal" in text:
            return "I noticed your recent research / validation angle."
        if "risk" in text or "drawdown" in text:
            return "I noticed your recent risk / drawdown angle."
        if "infra" in text or "infrastructure" in text or "platform" in text:
            return "I noticed your recent trading-infrastructure angle."
        if "ai" in text or "automation" in text:
            return "I noticed your recent automation angle."
        return "I noticed your recent crypto/trading posts."

    def personalize_row(self, row: dict[str, str], enrichment: dict[str, str]) -> dict[str, str]:
        out = dict(row)
        first = clean(row.get("first_name")) or "there"
        hook = self.hook_from_enrichment(enrichment)
        if not hook:
            out["agent_status"] = "base_copy_no_enrichment"
            return out

        base_connection = clean(row.get("connection_note"))
        base_follow_1 = clean(row.get("follow_up_1"))
        base_follow_2 = clean(row.get("follow_up_2"))
        prefix = f"{hook} "

        out["connection_note"] = self.trim(prefix + base_connection, 290)
        out["follow_up_1"] = (
            f"Thanks for connecting, {first}. {hook} "
            + self.remove_thanks_prefix(base_follow_1, first)
        )
        out["follow_up_2"] = base_follow_2
        out["post_hook"] = hook
        out["agent_status"] = "draft_enriched_from_local_content"
        return out

    @staticmethod
    def trim(value: str, limit: int) -> str:
        value = clean(value)
        if len(value) <= limit:
            return value
        return value[: limit - 1].rstrip() + "."

    @staticmethod
    def remove_thanks_prefix(value: str, first: str) -> str:
        value = clean(value)
        prefixes = [
            f"Thanks for connecting, {first}.",
            "Thanks for connecting.",
        ]
        for prefix in prefixes:
            if value.startswith(prefix):
                return value[len(prefix) :].strip()
        return value

    def write_custom_fields(self, rows: list[dict[str, str]]) -> None:
        headers = [
            "profile_url",
            "lh_id",
            "first_name",
            "last_name",
            "cs_sc_connection_note",
            "cs_sc_followup_1",
            "cs_sc_followup_2",
            "cs_sc_comment_first_post",
        ]
        profile_urls = self.profile_urls_by_lh_id()
        out_rows = []
        for row in rows:
            lh_id = row.get("person_id", "")
            out_rows.append(
                {
                    "profile_url": row.get("profile_url", "") or profile_urls.get(lh_id, ""),
                    "lh_id": lh_id,
                    "first_name": row.get("first_name", ""),
                    "last_name": row.get("last_name", ""),
                    "cs_sc_connection_note": row.get("connection_note", ""),
                    "cs_sc_followup_1": row.get("follow_up_1", ""),
                    "cs_sc_followup_2": row.get("follow_up_2", ""),
                    "cs_sc_comment_first_post": (
                        row.get("comment_first_post")
                        or "Useful perspective. Following this from the strategy-validation/tooling side."
                    ),
                }
            )
        write_csv(self.paths.agent_custom_fields_csv, out_rows, headers)

    def profile_urls_by_lh_id(self) -> dict[str, str]:
        result: dict[str, str] = {}
        for filename in [
            "crypto_rendersee_7_step_custom_fields_26.csv",
            "crypto_rendersee_7_step_people_26_lh_import.csv",
        ]:
            for row in read_csv(self.paths.campaign_dir / filename):
                lh_id = clean(row.get("lh_id"))
                profile_url = clean(row.get("profile_url"))
                if lh_id and profile_url and lh_id not in result:
                    result[lh_id] = profile_url
        return result


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Safe Linked Helper export/build pipeline")
    parser.add_argument("--campaign-dir", default=str(DEFAULT_CAMPAIGN_DIR))
    parser.add_argument("--source-campaign-id", type=int, default=2)
    parser.add_argument("--campaign-settings-export", default="")
    parser.add_argument("--run-sales-nav-export", action="store_true")
    parser.add_argument("--sales-nav-list-url", default="")
    parser.add_argument("--cdp-url", default="http://127.0.0.1:61126")
    parser.add_argument("--max-leads", type=int, default=30)
    parser.add_argument("--build-sales-nav-imports", action="store_true")
    parser.add_argument("--build-personalized-workbook", action="store_true")
    parser.add_argument("--build-lh-artifacts", action="store_true")
    parser.add_argument("--run-personalization-agent", action="store_true")
    parser.add_argument("--promote-agent-draft", action="store_true")
    parser.add_argument(
        "--personalizer-backend",
        choices=["deterministic", "codex-command"],
        default="deterministic",
    )
    parser.add_argument(
        "--codex-command",
        default="",
        help=(
            "Optional command template for codex-command backend. "
            "Available placeholders: {input}, {output}, {custom_fields}."
        ),
    )
    parser.add_argument("--enrichment-csv", default="")
    parser.add_argument("--dry-run", action="store_true")
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    campaign_dir = Path(args.campaign_dir).resolve()
    campaign_dir.mkdir(parents=True, exist_ok=True)

    export_path = (
        Path(args.campaign_settings_export).resolve()
        if args.campaign_settings_export
        else DEFAULT_EXPORT_DIR / f"campaign_{args.source_campaign_id}_settings.csv"
    )

    run_command(
        [
            sys.executable,
            "scripts/export_lh_campaign_settings_readonly.py",
            "--campaign-id",
            str(args.source_campaign_id),
            "--out",
            str(export_path),
        ],
        dry_run=args.dry_run,
    )

    if args.run_sales_nav_export:
        cmd = [
            sys.executable,
            "scripts/sales_nav_export_people_list.py",
            "--cdp-url",
            args.cdp_url,
            "--output",
            str(campaign_dir / "leads_import_template.csv"),
            "--max-leads",
            str(args.max_leads),
        ]
        if args.sales_nav_list_url:
            cmd += ["--list-url", args.sales_nav_list_url]
        run_command(cmd, dry_run=args.dry_run)

    if args.build_sales_nav_imports:
        run_command([sys.executable, "scripts/build_lh_import_from_sales_nav_export.py"], dry_run=args.dry_run)

    if args.build_personalized_workbook:
        run_command([sys.executable, "scripts/build_personalized_message_workbook_all_crypto.py"], dry_run=args.dry_run)

    if args.run_personalization_agent:
        paths = PipelinePaths(
            campaign_dir=campaign_dir,
            enrichment_csv=Path(args.enrichment_csv).resolve()
            if args.enrichment_csv
            else campaign_dir / "lead_content_enrichment.csv",
            agent_draft_csv=campaign_dir / "personalized_message_workbook_agent_draft.csv",
            agent_custom_fields_csv=campaign_dir / "crypto_rendersee_7_step_custom_fields_agent_draft.csv",
            agent_prompt_jsonl=campaign_dir / "personalization_agent_prompt_bundle.jsonl",
        )
        if args.dry_run:
            print(f"DRY_RUN personalization_agent input={paths.enrichment_csv}")
            print(f"DRY_RUN personalization_agent output={paths.agent_draft_csv}")
            print(f"DRY_RUN personalization_agent_prompt_bundle={paths.agent_prompt_jsonl}")
        else:
            draft_path, custom_path, count = DraftPersonalizationAgent(
                paths,
                backend=args.personalizer_backend,
                codex_command=args.codex_command,
            ).run()
            print(f"personalization_agent_draft={draft_path}")
            print(f"personalization_agent_custom_fields={custom_path}")
            print(f"personalization_agent_prompt_bundle={paths.agent_prompt_jsonl}")
            print(f"personalization_agent_count={count}")
            if args.promote_agent_draft:
                target_workbook = campaign_dir / "personalized_message_workbook_all_crypto_unique_26.csv"
                target_custom = campaign_dir / "crypto_rendersee_7_step_custom_fields_26.csv"
                target_workbook.write_text(draft_path.read_text(encoding="utf-8"), encoding="utf-8")
                target_custom.write_text(custom_path.read_text(encoding="utf-8"), encoding="utf-8")
                print(f"promoted_agent_draft_to={target_workbook}")
                print(f"promoted_agent_custom_fields_to={target_custom}")

    if args.build_lh_artifacts:
        run_command([sys.executable, "scripts/build_lh_crypto_7_step_import_artifacts.py"], dry_run=args.dry_run)

    print("safe_export_pipeline_done=true")
    print("send_or_start_performed=false")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
