"""Import a prepared campaign bundle through the Linked Helper UI.

This is the safe "import" entrypoint. It uses Linked Helper's own desktop UI
over the exposed DevTools port. It never clicks Start / Start campaign / Start
campaigns runner and never writes directly to lh.db.

Supported stages:

- upload campaign-settings CSV when the campaign does not exist;
- import people CSV into the campaign queue when the queue is empty;
- import campaign-level custom variables from CSV.
"""

from __future__ import annotations

import argparse
import os
import json
import re
import sqlite3
import sys
from pathlib import Path

from playwright.sync_api import Error as PlaywrightError
from playwright.sync_api import sync_playwright


ROOT = Path(__file__).resolve().parents[1]
DEFAULT_CAMPAIGN_DIR = ROOT / "campaigns" / "crypto_strategy_validation_gate1_2026_06"
DB_PATH = Path(os.environ["LH_DB_PATH"]).expanduser() if os.environ.get("LH_DB_PATH") else None
PORT_FILE = (
    Path(os.environ["LH_DEVTOOLS_PORT_FILE"]).expanduser()
    if os.environ.get("LH_DEVTOOLS_PORT_FILE")
    else None
)


if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")


def db_connect() -> sqlite3.Connection:
    if DB_PATH is None:
        raise RuntimeError("Set LH_DB_PATH to your Linked Helper lh.db path before running this script.")
    con = sqlite3.connect(f"file:{DB_PATH.as_posix()}?mode=ro", uri=True)
    con.row_factory = sqlite3.Row
    return con


def newest_campaign_id_by_name(name: str) -> int | None:
    with db_connect() as con:
        row = con.execute(
            "SELECT id FROM campaigns WHERE name=? ORDER BY id DESC LIMIT 1",
            (name,),
        ).fetchone()
    return int(row["id"]) if row else None


def campaign_snapshot(campaign_id: int) -> dict[str, object]:
    with db_connect() as con:
        campaign = con.execute(
            "SELECT id,name,is_paused,is_valid,is_hidden,is_archived FROM campaigns WHERE id=?",
            (campaign_id,),
        ).fetchone()
        if not campaign:
            raise RuntimeError(f"Campaign not found: {campaign_id}")
        actions = con.execute(
            """
            SELECT a.id, ac.actionType, COUNT(DISTINCT atp.id) AS target_count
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
            WHERE a.campaign_id=?
            GROUP BY a.id, ac.actionType
            ORDER BY a.id
            """,
            (campaign_id,),
        ).fetchall()
        fields = con.execute(
            """
            SELECT field_name, level, COUNT(*) AS count, COUNT(DISTINCT person_id) AS people
            FROM person_custom_fields
            WHERE campaign_id=?
            GROUP BY field_name, level
            ORDER BY field_name
            """,
            (campaign_id,),
        ).fetchall()
    return {
        "campaign": dict(campaign),
        "actions": [dict(row) for row in actions],
        "custom_fields": [dict(row) for row in fields],
    }


def first_action_target_count(campaign_id: int) -> int:
    snap = campaign_snapshot(campaign_id)
    actions = snap["actions"]
    if not actions:
        return 0
    return int(actions[0]["target_count"])


def custom_fields_complete(campaign_id: int, expected_people: int) -> bool:
    required = {
        "cs_sc_connection_note",
        "cs_sc_followup_1",
        "cs_sc_followup_2",
        "cs_sc_comment_first_post",
    }
    fields = campaign_snapshot(campaign_id)["custom_fields"]
    counts = {row["field_name"]: int(row["people"]) for row in fields}
    return all(counts.get(field) == expected_people for field in required)


def selected_front_page(browser):
    page = next(
        (
            item
            for item in browser.contexts[0].pages
            if item.url.startswith("file:///") and "@linked-helper/front" in item.url
        ),
        None,
    )
    if page is None:
        raise RuntimeError("Linked Helper frontend page not found")
    return page


def snapshot_body(page, limit: int = 3000) -> str:
    try:
        return " ".join(page.locator("body").inner_text(timeout=2_000).split())[:limit]
    except PlaywrightError:
        return ""


def click_ok_if_visible(page) -> None:
    ok = page.get_by_role("button", name="OK", exact=True)
    if ok.count() > 0:
        try:
            if ok.first.is_visible(timeout=500):
                ok.first.click(timeout=5_000)
                page.wait_for_timeout(500)
        except PlaywrightError:
            pass


def button_by_text(page, text: str):
    button = page.get_by_role("button", name=text, exact=True)
    if button.count() < 1:
        raise RuntimeError(f"Button not found: {text}")
    return button.first


def upload_campaign_settings(page, csv_path: Path, campaign_name: str, dry_run: bool) -> int:
    existing_id = newest_campaign_id_by_name(campaign_name)
    if existing_id:
        print(f"campaign_exists=true id={existing_id}")
        return existing_id
    if dry_run:
        print(f"DRY_RUN upload_campaign_settings csv={csv_path}")
        return 0

    base_url = page.url.split("#", 1)[0]
    page.goto(base_url + "#/campaigns-list", wait_until="domcontentloaded", timeout=15_000)
    page.wait_for_timeout(1_000)
    click_ok_if_visible(page)

    body = snapshot_body(page)
    if "Upload Campaigns from LH CSV" not in body:
        button_by_text(page, "Upload campaigns").click(timeout=5_000)
        page.wait_for_timeout(500)

    file_input = page.locator("input[type='file']")
    if file_input.count() >= 1:
        file_input.first.set_input_files(str(csv_path))
    else:
        with page.expect_file_chooser(timeout=5_000) as chooser:
            button_by_text(page, "Choose file").click(timeout=5_000)
        chooser.value.set_files(str(csv_path))
    page.wait_for_timeout(500)

    for name in ["Upload", "Continue", "Import", "Create", "Next"]:
        candidates = page.get_by_role("button", name=name, exact=True)
        for index in range(candidates.count()):
            candidate = candidates.nth(index)
            try:
                if candidate.is_visible(timeout=300) and candidate.is_enabled(timeout=300):
                    candidate.click(timeout=5_000)
                    page.wait_for_timeout(3_000)
                    found = newest_campaign_id_by_name(campaign_name)
                    if found:
                        print(f"campaign_uploaded=true id={found}")
                        return found
            except PlaywrightError:
                continue
    raise RuntimeError("Campaign upload did not produce the expected campaign")


def open_campaign_queue(page, campaign_id: int) -> None:
    base_url = page.url.split("#", 1)[0]
    page.goto(
        base_url + f"#/campaign/{campaign_id}/lists?campaign-list.list-type=queue",
        wait_until="domcontentloaded",
        timeout=15_000,
    )
    page.wait_for_timeout(1_500)


def import_people_csv(page, campaign_id: int, csv_path: Path, expected_people: int, dry_run: bool) -> None:
    existing = first_action_target_count(campaign_id)
    if existing >= expected_people:
        print(f"people_import_skip_existing_count={existing}")
        return
    if dry_run:
        print(f"DRY_RUN import_people campaign_id={campaign_id} csv={csv_path}")
        return

    open_campaign_queue(page, campaign_id)
    body = snapshot_body(page, 6000)
    if "Choose a source to fill your campaign with profiles" not in body:
        # This is intentionally narrow. It opens the source selector area but
        # never clicks Collect or Start.
        source_text = page.get_by_text("Profiles source", exact=True)
        if source_text.count() < 1:
            raise RuntimeError("People source panel not visible and Profiles source control not found")
        source_text.first.click(timeout=5_000)
        page.wait_for_timeout(1_000)

    upload_source = page.get_by_text(re.compile(r"Upload Profiles|Upload LinkedIn URLs", re.I))
    if upload_source.count() > 0:
        upload_source.first.click(timeout=5_000)
        page.wait_for_timeout(1_000)

    select_buttons = page.get_by_role("button", name=re.compile(r"Select file|Choose file", re.I))
    if select_buttons.count() >= 2:
        with page.expect_file_chooser(timeout=5_000) as chooser:
            select_buttons.nth(1).click(timeout=5_000)
        chooser.value.set_files(str(csv_path))
    elif select_buttons.count() == 1:
        with page.expect_file_chooser(timeout=5_000) as chooser:
            select_buttons.first.click(timeout=5_000)
        chooser.value.set_files(str(csv_path))
    else:
        file_inputs = page.locator("input[type='file']")
        if file_inputs.count() < 1:
            raise RuntimeError("People import file input not found")
        file_inputs.first.set_input_files(str(csv_path))
    page.wait_for_timeout(1_000)

    import_buttons = page.get_by_role("button", name="Import", exact=True)
    clicked = False
    for index in reversed(range(import_buttons.count())):
        button = import_buttons.nth(index)
        try:
            if button.is_visible(timeout=300) and button.is_enabled(timeout=300):
                button.click(timeout=5_000)
                clicked = True
                break
        except PlaywrightError:
            continue
    if not clicked:
        raise RuntimeError("People import confirmation button not found")
    page.wait_for_timeout(5_000)
    print(f"people_import_attempted=true resulting_first_action_count={first_action_target_count(campaign_id)}")


def select_all_queue_rows(page, expected_people: int) -> None:
    body = snapshot_body(page, 4000)
    if f"All {expected_people} / {expected_people}" in body:
        return
    checkboxes = page.locator("input[type='checkbox']")
    for index in range(checkboxes.count()):
        checkbox = checkboxes.nth(index)
        try:
            box = checkbox.bounding_box(timeout=300)
            if box and 150 <= box["y"] <= 230:
                checkbox.click(timeout=5_000)
                page.wait_for_timeout(800)
                return
        except PlaywrightError:
            continue
    raise RuntimeError("Could not select all queue rows")


def click_button_with_tooltip(page, phrase: str) -> None:
    buttons = page.locator("button")
    for index in range(buttons.count()):
        button = buttons.nth(index)
        try:
            if not button.is_visible(timeout=100):
                continue
            box = button.bounding_box(timeout=100)
            if not box or box["y"] < 150 or box["y"] > 270:
                continue
            button.hover(timeout=2_000)
            page.wait_for_timeout(350)
            body = snapshot_body(page, 6000)
            if phrase.casefold() in body.casefold():
                button.click(timeout=5_000)
                page.wait_for_timeout(1_000)
                return
        except PlaywrightError:
            continue
    raise RuntimeError(f"Button with tooltip not found: {phrase}")


def import_custom_fields(
    page,
    campaign_id: int,
    csv_path: Path,
    expected_people: int,
    dry_run: bool,
    force: bool = False,
) -> None:
    if not force and custom_fields_complete(campaign_id, expected_people):
        print("custom_fields_skip_existing_complete=true")
        return
    if dry_run:
        print(f"DRY_RUN import_custom_fields campaign_id={campaign_id} csv={csv_path} force={force}")
        return

    open_campaign_queue(page, campaign_id)
    select_all_queue_rows(page, expected_people)
    click_button_with_tooltip(page, "Custom variables")

    file_inputs = page.locator("input[type='file']")
    if file_inputs.count() >= 1:
        file_inputs.first.set_input_files(str(csv_path))
    else:
        with page.expect_file_chooser(timeout=5_000) as chooser:
            button_by_text(page, "Choose file").click(timeout=5_000)
        chooser.value.set_files(str(csv_path))
    page.wait_for_timeout(1_000)

    button_by_text(page, "Next").click(timeout=5_000)
    page.wait_for_timeout(2_000)
    body = snapshot_body(page, 6000)
    if "profile_url" not in body:
        raise RuntimeError("Custom fields mapping did not detect profile_url")
    button_by_text(page, "Upload").click(timeout=5_000)
    page.wait_for_timeout(5_000)
    print(f"custom_fields_imported_complete={custom_fields_complete(campaign_id, expected_people)}")


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Safe Linked Helper UI import pipeline")
    parser.add_argument("--campaign-dir", default=str(DEFAULT_CAMPAIGN_DIR))
    parser.add_argument("--campaign-name", default="crypto Rendersee 7-step")
    parser.add_argument("--campaign-id", type=int, default=0)
    parser.add_argument("--expected-people", type=int, default=26)
    parser.add_argument("--campaign-settings-csv", default="")
    parser.add_argument("--people-csv", default="")
    parser.add_argument("--skip-campaign", action="store_true")
    parser.add_argument("--skip-people", action="store_true")
    parser.add_argument("--skip-custom-fields", action="store_true")
    parser.add_argument("--custom-fields-csv", default="")
    parser.add_argument(
        "--force-custom-fields",
        action="store_true",
        help="Upload custom fields even when the campaign already has complete custom-field coverage.",
    )
    parser.add_argument("--dry-run", action="store_true")
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    campaign_dir = Path(args.campaign_dir).resolve()
    campaign_settings = (
        Path(args.campaign_settings_csv).resolve()
        if args.campaign_settings_csv
        else campaign_dir / "crypto_rendersee_7_step_campaign_settings_lh_upload.csv"
    )
    people_csv = (
        Path(args.people_csv).resolve()
        if args.people_csv
        else campaign_dir / "crypto_rendersee_7_step_people_26_lh_import.csv"
    )
    custom_csv = Path(args.custom_fields_csv).resolve() if args.custom_fields_csv else campaign_dir / "crypto_rendersee_7_step_custom_fields_26.csv"

    print("safe_import_pipeline=true")
    print("send_or_start_performed=false")

    campaign_id = args.campaign_id or newest_campaign_id_by_name(args.campaign_name) or 0
    if args.dry_run:
        print(f"DRY_RUN initial_campaign_id={campaign_id}")

    with sync_playwright() as p:
        if PORT_FILE is None:
            raise RuntimeError("Set LH_DEVTOOLS_PORT_FILE to your Linked Helper DevToolsActivePort path.")
        if not PORT_FILE.exists():
            raise RuntimeError(f"Linked Helper DevTools port file not found: {PORT_FILE}")
        port = PORT_FILE.read_text(encoding="utf-8").splitlines()[0].strip()
        browser = p.chromium.connect_over_cdp(f"http://127.0.0.1:{port}")
        page = selected_front_page(browser)

        if not args.skip_campaign and campaign_id == 0:
            campaign_id = upload_campaign_settings(page, campaign_settings, args.campaign_name, args.dry_run)
        if campaign_id == 0 and not (args.dry_run and args.skip_people and args.skip_custom_fields):
            raise RuntimeError("Campaign id is unknown; cannot continue import")

        if not args.skip_people:
            import_people_csv(page, campaign_id, people_csv, args.expected_people, args.dry_run)
        if not args.skip_custom_fields:
            import_custom_fields(
                page,
                campaign_id,
                custom_csv,
                args.expected_people,
                args.dry_run,
                force=args.force_custom_fields,
            )

    if not args.dry_run:
        print(json.dumps(campaign_snapshot(campaign_id), ensure_ascii=False, indent=2))
    print("safe_import_pipeline_done=true")
    print("send_or_start_performed=false")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
