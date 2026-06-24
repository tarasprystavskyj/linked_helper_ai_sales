"""Build a generic 9-step Linked Helper AI bridge campaign-settings CSV.

This writes local import artifacts only. It does not modify Linked Helper's DB,
does not import through the UI, and does not start or send outreach.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]

ACTION_TYPES = [
    "VisitAndExtract",
    "SendPersonToWebhook",
    "Waiter",
    "Follow",
    "InvitePerson",
    "PersonPostsLiker",
    "FilterContactsOutOfMyNetwork",
    "MessageToPerson",
    "CheckForReplies",
]


if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")


def md5_text(value: str) -> str:
    return hashlib.md5(value.encode("utf-8")).hexdigest()


def row_checksum(row: dict[str, str], headers: list[str]) -> str:
    values = []
    for header in headers:
        value = row.get(header, "")
        values.append(str(value).replace("\r\n", " ").replace("\r", " ").replace("\n", " "))
    return md5_text("_lh_".join(values))


def campaign_row_checksum(row: dict[str, str], headers: list[str]) -> str:
    allowed_to_modify_prefixes = [
        "campaign_name",
        "campaign_description",
        "action_name",
        "action_description",
        "add_tags_successful",
        "add_tags_replied",
        "remove_tags_successful",
        "remove_tags_replied",
    ]
    filtered_headers = [
        header
        for header in headers
        if not any(header.startswith(prefix) for prefix in allowed_to_modify_prefixes)
    ]
    return row_checksum(row, filtered_headers)


def text_template_var(field_name: str) -> dict:
    return {
        "type": "variants",
        "variants": [
            {
                "type": "variant",
                "child": {
                    "type": "group",
                    "children": [{"type": "var", "name": field_name}],
                },
            }
        ],
    }


def action_settings(action_type: str, args: argparse.Namespace) -> tuple[str, str, str, str]:
    if action_type == "VisitAndExtract":
        settings = {
            "extractEmailsFromSnovIO": False,
            "snovIoAPISettings": {},
            "extractEmailsFromApollo": False,
            "apolloAPISettings": {},
            "extractCurrentOrganizations": True,
        }
        return json.dumps(settings, separators=(",", ":")), "60000", "10", ""
    if action_type == "SendPersonToWebhook":
        settings = {
            "url": args.webhook_url,
            "convertMultiLine": True,
            "exportAsFlatObject": True,
            "exportSettings": {
                "miniProfileFields": {
                    "fullName": True,
                    "lastName": True,
                    "avatar": False,
                    "headline": True,
                    "originalValues": True,
                    "customValues": True,
                },
                "positions": 1,
                "positionFields": {
                    "defaultPositionFlag": True,
                    "title": True,
                    "locationName": True,
                    "description": True,
                    "dateStart": True,
                    "dateEnd": True,
                },
                "educations": 1,
                "educationFields": {
                    "degreeName": True,
                    "fieldOfStudy": True,
                    "description": True,
                    "dateStart": True,
                    "dateEnd": True,
                },
                "phoneNumbers": 0,
                "websites": 1,
                "messengers": 0,
                "languages": 0,
                "thirdPartyEmails": 0,
                "fullMessagingHistory": False,
                "campaignMessagingHistory": False,
            },
        }
        return json.dumps(settings, separators=(",", ":")), "60000", "10", ""
    if action_type == "Waiter":
        return json.dumps({"delay": args.wait_hours}, separators=(",", ":")), "60000", "-1", ""
    if action_type == "Follow":
        return json.dumps({"mode": "follow", "skipIfUnfollowable": True}, separators=(",", ":")), "60000", "10", ""
    if action_type == "InvitePerson":
        settings = {
            "messageTemplate": text_template_var(args.connection_field),
            "saveAsLeadSN": False,
            "extractEmailFromPAS": False,
            "emailCustomFieldName": None,
        }
        return json.dumps(settings, separators=(",", ":")), "60000", "10", ""
    if action_type == "PersonPostsLiker":
        settings = {
            "numberOfArticles": 0,
            "numberOfPosts": 1,
            "messageTemplate": text_template_var(args.comment_field),
            "skipIfNotLiked": True,
            "shouldAddComment": True,
        }
        return json.dumps(settings, separators=(",", ":")), "60000", "10", ""
    if action_type == "FilterContactsOutOfMyNetwork":
        settings = {"launchAutoCancelInvites": True, "cancelInvitesOlderThan": 2592000000}
        return json.dumps(settings, separators=(",", ":")), "3600000", "-1", ""
    if action_type == "MessageToPerson":
        settings = {
            "messageTemplate": text_template_var(args.message_field),
            "rejectIfReplied": False,
            "rejectIfRepliedWithinCampaign": True,
            "rejectIfMessagedAfterPreviousCampaignMessage": True,
            "rejectIfMessaged": False,
            "subjectTemplate": {"type": "group", "children": []},
        }
        return json.dumps(settings, separators=(",", ":")), "60000", "10", ""
    if action_type == "CheckForReplies":
        settings = {
            "moveToSuccessfulAfterMs": 86400000,
            "treatMessageAcceptedAsReply": False,
            "keepInQueueIfRequestIsNotAccepted": True,
        }
        return json.dumps(settings, separators=(",", ":")), "3600000", "-1", ""
    raise ValueError(action_type)


def build_campaign_settings(args: argparse.Namespace) -> Path:
    out = Path(args.out).resolve() if args.out else Path(args.campaign_dir).resolve() / "campaign_settings_9_step_ai_bridge_lh_upload.csv"
    out.parent.mkdir(parents=True, exist_ok=True)

    headers = ["campaign_id", "campaign_type", "campaign_name", "campaign_description"]
    for index in range(1, len(ACTION_TYPES) + 1):
        headers += [
            f"action_type_{index}",
            f"action_name_{index}",
            f"action_description_{index}",
            f"action_settings_{index}",
            f"action_cool_down_{index}",
            f"action_max_action_results_per_iteration_{index}",
            f"action_override_platform_{index}",
        ]
    checksum_header = md5_text("_lh_".join(headers))
    full_headers = headers + [checksum_header]

    row = {
        "campaign_id": "2",
        "campaign_type": "People",
        "campaign_name": args.campaign_name,
        "campaign_description": args.description,
    }
    names = {
        "SendPersonToWebhook": "AI personalization webhook bridge",
        "Waiter": "AI draft review buffer",
        "FilterContactsOutOfMyNetwork": "check who's already accepted invitations",
    }
    descriptions = {
        "PersonPostsLiker": (
            "Comment on at most one post. numberOfArticles=0 prevents duplicate "
            "comments on a post and article from the same lead."
        ),
        "Waiter": "Wait buffer for local AI custom-field generation/import.",
    }

    for index, action_type in enumerate(ACTION_TYPES, 1):
        settings, cool_down, max_results, override = action_settings(action_type, args)
        row[f"action_type_{index}"] = action_type
        row[f"action_name_{index}"] = names.get(action_type, "")
        row[f"action_description_{index}"] = descriptions.get(action_type, "")
        row[f"action_settings_{index}"] = settings
        row[f"action_cool_down_{index}"] = cool_down
        row[f"action_max_action_results_per_iteration_{index}"] = max_results
        row[f"action_override_platform_{index}"] = override
    row[checksum_header] = campaign_row_checksum(row, headers)

    with out.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=full_headers)
        writer.writeheader()
        writer.writerow(row)
    return out


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Build generic 9-step AI bridge campaign settings")
    parser.add_argument("--campaign-dir", required=True)
    parser.add_argument("--campaign-name", required=True)
    parser.add_argument("--description", default="9-step AI bridge campaign settings artifact.")
    parser.add_argument("--webhook-url", required=True)
    parser.add_argument("--connection-field", required=True)
    parser.add_argument("--message-field", required=True)
    parser.add_argument("--comment-field", required=True)
    parser.add_argument("--wait-hours", type=float, default=1)
    parser.add_argument("--out", default="")
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    out = build_campaign_settings(args)
    print(f"campaign_settings={out}")
    print("person_posts_liker_number_of_posts=1")
    print("person_posts_liker_number_of_articles=0")
    print("send_or_start_performed=false")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
