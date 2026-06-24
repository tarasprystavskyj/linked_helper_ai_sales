"""Build a Linked Helper people-import CSV from a reviewed search CSV.

The script reads only local campaign-scoped CSV files and writes a derived
Linked Helper-format CSV using a previously exported LH header as a template.
It does not touch Linked Helper's DB, browser storage, or campaigns.
"""

from __future__ import annotations

import argparse
import csv
import re
import sys
from pathlib import Path


DEFAULT_LH_EXPORT_SAMPLE = ""


if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")


def clean(value: object) -> str:
    return " ".join(str(value or "").replace("\xa0", " ").split()).strip()


def sales_nav_id(url: str) -> str:
    match = re.search(r"/sales/lead/([^,/?#]+)", url)
    return match.group(1) if match else ""


def full_name(row: dict[str, str]) -> str:
    return clean(f"{clean(row.get('first_name'))} {clean(row.get('last_name'))}")


def build_lh_row(header: list[str], row: dict[str, str], tag: str, note_prefix: str) -> dict[str, str]:
    result = {field: "" for field in header}
    first_name = clean(row.get("first_name"))
    last_name = clean(row.get("last_name"))
    name = full_name(row)
    position = clean(row.get("position"))
    company = clean(row.get("company"))
    profile_url = clean(row.get("profile_url"))
    lead_id = sales_nav_id(profile_url)
    note = clean(f"{note_prefix} {clean(row.get('relevance_reason'))} {clean(row.get('source_keywords'))}")

    mapping = {
        "id": lead_id,
        "id_type": "sales-navigator-lead-url" if lead_id else "profile-url",
        "full_name": name,
        "first_name": first_name,
        "last_name": last_name,
        "original_full_name": name,
        "original_first_name": first_name,
        "original_last_name": last_name,
        "custom_first_name": first_name,
        "custom_last_name": last_name,
        "profile_url": profile_url,
        "headline": position,
        "original_headline": position,
        "current_company_position": position,
        "original_current_company_position": position,
        "current_company_custom_position": position,
        "current_company": company,
        "original_current_company": company,
        "current_company_custom": company,
        "tags": tag,
        "note": note,
    }
    for key, value in mapping.items():
        if key in result:
            result[key] = value
    return result


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser()
    parser.add_argument("--input", required=True)
    parser.add_argument("--output", required=True)
    parser.add_argument("--tag", required=True)
    parser.add_argument("--note-prefix", required=True)
    parser.add_argument(
        "--sample",
        default=DEFAULT_LH_EXPORT_SAMPLE,
        help="Path to a Linked Helper profiles CSV exported by your own account; used only as a header template.",
    )
    parser.add_argument("--max-rows", type=int, default=12)
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    input_path = Path(args.input)
    output_path = Path(args.output)
    if not args.sample:
        raise SystemExit("--sample is required. Export one safe sample profile CSV from your own Linked Helper account.")
    sample_path = Path(args.sample)

    with input_path.open("r", encoding="utf-8-sig", newline="") as handle:
        rows = list(csv.DictReader(handle))
    rows = [row for row in rows if clean(row.get("profile_url"))]
    if args.max_rows > 0:
        rows = rows[: args.max_rows]

    with sample_path.open("r", encoding="utf-8-sig", newline="") as handle:
        lh_header = next(csv.reader(handle))

    output_path.parent.mkdir(parents=True, exist_ok=True)
    with output_path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=lh_header)
        writer.writeheader()
        writer.writerows(build_lh_row(lh_header, row, args.tag, args.note_prefix) for row in rows)

    print(f"rows={len(rows)}")
    print(f"output={output_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
