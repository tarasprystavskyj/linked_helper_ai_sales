"""Scaffold for external Linked Helper AI action stages.

This module intentionally implements only local, draft-only helpers:

- `analyze-content` enriches local profile export rows into a draft
  Linked Helper custom-variables CSV and a prompt bundle for
  `GPT-5.3-Codex-Spark`.
- `select-profiles` scores local candidate rows against ICP constraints and
  emits a reviewed leads CSV.

The script never opens Linked Helper internals, never starts campaigns, never
reads/writes lh.db, and never performs LinkedIn scraping.
"""

from __future__ import annotations

import argparse
import csv
import json
import re
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any


ROOT = Path(__file__).resolve().parents[1]
DEFAULT_CAMPAIGN_DIR = ROOT / "campaigns" / "crypto_strategy_validation_gate1_2026_06"
DEFAULT_CONFIG_PATH = DEFAULT_CAMPAIGN_DIR / "ai_plugin_config.example.json"
LH_CUSTOM_FIELDS_HEADERS = [
    "profile_url",
    "lh_id",
    "first_name",
    "last_name",
    "cs_sc_connection_note",
    "cs_sc_followup_1",
    "cs_sc_followup_2",
    "cs_sc_comment_first_post",
]

MOJIBAKE_REPLACEMENTS = {
    "вЂ”": "-",
    "вЂ“": "-",
    "вЂ™": "'",
    "вЂњ": '"',
    "вЂќ": '"',
    "вЂў": "-",
    "вљЎ": "",
    "â€”": "-",
    "â€“": "-",
    "â€™": "'",
    "â€œ": '"',
    "â€\u009d": '"',
    "â€¢": "-",
    "⚡": "",
}


if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")


def repair_mojibake(text: str) -> str:
    for bad, good in MOJIBAKE_REPLACEMENTS.items():
        text = text.replace(bad, good)
    return text


def clean(value: object) -> str:
    text = repair_mojibake(str(value or "").replace("\xa0", " "))
    text = re.sub(r"\s+([.,!?;:])", r"\1", text)
    text = re.sub(r"([.!?]){2,}", r"\1", text)
    return " ".join(text.split()).strip()


def sentence_fragment(value: str) -> str:
    text = clean(value).strip()
    text = text.rstrip(" .")
    if text.startswith("A "):
        text = "a " + text[2:]
    return text


def read_csv_rows(path: Path) -> list[dict[str, str]]:
    with path.open("r", encoding="utf-8-sig", newline="") as handle:
        rows = list(csv.DictReader(handle))
    return [{k: clean(v) for k, v in row.items()} for row in rows]


def write_csv_rows(path: Path, rows: list[dict[str, str]], fieldnames: list[str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)


def write_jsonl(path: Path, rows: list[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="\n") as handle:
        for row in rows:
            handle.write(json.dumps(row, ensure_ascii=False) + "\n")


def has_any(text: str, terms: list[str]) -> bool:
    lowered = text.casefold()
    return any(term.casefold() in lowered for term in terms)


def any_term_map(text: str, terms: list[str], separator: str = ",") -> str:
    lowered = text.casefold()
    found = [term for term in terms if term.casefold() in lowered]
    return separator.join(found)


def parse_lh_id(row: dict[str, str], fallback_url: str) -> str:
    explicit = clean(row.get("lh_id") or row.get("lhId") or row.get("lh-id"))
    if explicit:
        return explicit

    lead_id = re.search(r"/sales/lead/([^/?#]+)", fallback_url)
    if lead_id:
        return lead_id.group(1)

    profile_id = re.search(r"linkedin\.com/in/([^/?#]+)", fallback_url)
    if profile_id:
        return profile_id.group(1)
    return ""


def pick(*values: str | None) -> str:
    for value in values:
        cleaned = clean(value)
        if cleaned:
            return cleaned
    return ""


def flatten_for_match(row: dict[str, str], *field_names: str) -> str:
    return " ".join(clean(row.get(name)) for name in field_names).strip().casefold()


def choose_text(row: dict[str, str], *keys: str) -> str:
    for key in keys:
        value = clean(row.get(key))
        if value:
            return value
    return ""


def concise_topic(value: str, max_words: int = 16) -> str:
    text = clean(value)
    text = re.sub(r"https?://\S+", "", text)
    words = text.split()
    if len(words) > max_words:
        text = " ".join(words[:max_words]).rstrip(" ,.;:") + "..."
    return text


def trim_to_limit(value: str, limit: int) -> str:
    text = clean(value)
    if len(text) <= limit:
        return text
    text = text[: limit - 1].rstrip(" ,;:")
    last_stop = max(text.rfind("."), text.rfind("!"), text.rfind("?"))
    if last_stop >= max(40, limit // 2):
        text = text[: last_stop + 1]
    else:
        text = text.rstrip(".") + "."
    return clean(text)


@dataclass
class PluginConfig:
    product_description: str
    icp: dict[str, Any]

    @staticmethod
    def from_json(path: Path) -> "PluginConfig":
        if not path.exists():
            raise RuntimeError(f"Config not found: {path}")
        with path.open("r", encoding="utf-8") as handle:
            payload = json.load(handle)

        product_description = clean(payload.get("product_description"))
        icp = payload.get("icp") if isinstance(payload.get("icp"), dict) else {}
        if not product_description:
            raise RuntimeError("Config must include non-empty product_description")
        if not isinstance(icp, dict) or not icp:
            raise RuntimeError("Config must include an icp object")

        return PluginConfig(product_description=product_description, icp=icp)

    def icp_value(self, key: str, default: Any) -> Any:
        return self.icp.get(key, default)

    def score_keywords(self, key: str, default: list[str]) -> list[str]:
        return [clean(v) for v in self.icp_value(key, default)]

    def custom_field_names(self) -> dict[str, str]:
        configured = self.icp_value("custom_fields", {})
        if not isinstance(configured, dict):
            configured = {}
        defaults = {
            "connection_note": "cs_sc_connection_note",
            "follow_up_1": "cs_sc_followup_1",
            "follow_up_2": "cs_sc_followup_2",
            "comment_first_post": "cs_sc_comment_first_post",
        }
        for key, value in configured.items():
            value = clean(value)
            if key in defaults and value:
                defaults[key] = value
        return defaults


class _SafeTemplate(dict[str, str]):
    def __missing__(self, key: str) -> str:
        return "{" + key + "}"


class ProfileAnalyzer:
    def __init__(self, config: PluginConfig):
        self.config = config
        self.custom_fields = config.custom_field_names()

    def _template_context(self, first_name: str, last_name: str, hook: str) -> dict[str, str]:
        return {
            "first_name": first_name or "there",
            "last_name": last_name,
            "product_description": sentence_fragment(self.config.product_description),
            "product_name": clean(self.config.icp_value("product_name", self.config.product_description)),
            "product_goal": clean(self.config.icp_value("product_goal", self.config.icp_value("goals", ""))),
            "product_value": clean(self.config.icp_value("product_value", "")),
            "hook": hook,
        }

    def _render_template(self, template: str, first_name: str, last_name: str, hook: str) -> str:
        return template.format_map(_SafeTemplate(self._template_context(first_name, last_name, hook)))

    def analyze(self, enrichment_rows: list[dict[str, str]]) -> tuple[list[dict[str, str]], list[dict[str, Any]]]:
        custom_rows: list[dict[str, str]] = []
        prompt_rows: list[dict[str, Any]] = []

        for row in enrichment_rows:
            first_name = pick(row.get("first_name"), row.get("First Name"), row.get("first"))
            last_name = pick(row.get("last_name"), row.get("Last Name"), row.get("last"))
            profile_url = pick(row.get("profile_url"), row.get("profileUrl"), row.get("url"), row.get("link"))
            lh_id = parse_lh_id(row, profile_url)

            company = pick(row.get("company"), row.get("organization"))
            position = pick(row.get("position"), row.get("role"), row.get("headline"))
            segment = pick(row.get("segment"), row.get("audience_segment"))
            segment_angle = pick(row.get("angle"), row.get("context"))

            hook = choose_text(
                row,
                "hook",
                "hook_from_content",
                "post_hook_to_verify",
                "relevance_reason",
            )
            hook = clean(hook)
            if hook and not hook.endswith("."):
                hook = hook + "."

            connection_note = self._render_connection_note(first_name, last_name, hook)
            follow_up_1 = self._render_follow_up_1(first_name, last_name, hook)
            follow_up_2 = self._render_follow_up_2(first_name, last_name, hook)
            comment, comment_context_available = self._render_post_comment(row)

            custom_rows.append(
                {
                    "profile_url": profile_url,
                    "lh_id": lh_id,
                    "first_name": first_name,
                    "last_name": last_name,
                    self.custom_fields["connection_note"]: connection_note,
                    self.custom_fields["follow_up_1"]: follow_up_1,
                    self.custom_fields["follow_up_2"]: follow_up_2,
                    self.custom_fields["comment_first_post"]: comment,
                }
            )

            prompt_rows.append(
                {
                    "task": "draft_linkedin_custom_variables",
                    "safety": {
                        "mode": "draft_only",
                        "do_not_send": True,
                        "do_not_claim_guaranteed_returns": True,
                        "output_must_be_csv_fields_only": True,
                    },
                    "model_hint": "GPT-5.3-Codex-Spark",
                    "lead": {
                        "lh_id": lh_id,
                        "first_name": first_name,
                        "last_name": last_name,
                        "position": position,
                        "company": company,
                        "segment": segment,
                        "angle": segment_angle,
                    },
                    "product": {
                        "name": clean(self.config.icp_value("product_name", self.config.product_description)),
                        "goal": clean(
                            self.config.icp_value(
                                "product_goal",
                                self.config.icp_value("goals", "get a reply and expert reaction, not sell aggressively"),
                            )
                        ),
                        "value": clean(self.config.icp_value("product_value", "")),
                        "icp": self.config.icp,
                    },
                    "enrichment": {k: row.get(k, "") for k in [
                        "profile_url",
                        "headline",
                        "about",
                        "activity_notes",
                        "recent_posts",
                        "interests",
                    ] if k in row},
                    "current_copy": {
                        "connection_note": connection_note,
                        "follow_up_1": follow_up_1,
                        "follow_up_2": follow_up_2,
                        "comment_first_post": comment,
                        "comment_context_available": comment_context_available,
                    },
                    "expected_fields": list(self.custom_fields.values()),
                }
            )

        return custom_rows, prompt_rows

    def _render_post_comment(self, row: dict[str, str]) -> tuple[str, bool]:
        post_context = choose_text(row, "recent_posts", "activity_notes", "post_hook_to_verify")
        product_name = clean(self.config.icp_value("product_name", self.config.product_description))
        if not post_context:
            profile_context = flatten_for_match(
                row,
                "headline",
                "company",
                "position",
                "about",
                "interests",
                "hook",
            )
            variants = self.config.icp_value("comment_variants_without_post_context", [])
            if isinstance(variants, list) and variants:
                basis = clean(row.get("profile_url") or row.get("lh_id") or profile_context)
                index = sum(ord(char) for char in basis) % len(variants)
                rendered = self._render_comment_template(str(variants[index]), row, "")
                if rendered:
                    return (rendered, False)
            if has_any(profile_context, ["recruit", "talent", "hiring", "search"]):
                comment = (
                    "Useful angle. From the crypto/quant side, the strongest teams seem to combine research taste, "
                    "trading infrastructure, and live-risk discipline."
                )
            elif has_any(profile_context, ["liquidity", "market making", "asset management", "otc", "execution"]):
                comment = (
                    "This resonates. I keep seeing liquidity, execution, and risk constraints decide whether a "
                    "strategy stays credible outside the backtest."
                )
            elif has_any(profile_context, ["infra", "developer", "engineer", "api", "latency", "data"]):
                comment = (
                    "Good point. In trading systems the useful part is often whether data, execution, risk, and "
                    "monitoring assumptions survive live conditions."
                )
            elif has_any(profile_context, ["quant", "research", "trader", "alpha", "systematic"]):
                comment = (
                    "Interesting. For crypto strategies, the key question is how to separate durable edge from a "
                    "clean-looking backtest before trusting it live."
                )
            else:
                comment = pick(
                    self.config.icp_value("default_comment_without_post_context", ""),
                    "Useful perspective. I keep coming back to the same question in crypto trading: what evidence makes a strategy credible after the backtest?",
                )
            return (comment, False)

        topic = concise_topic(post_context)
        template = clean(self.config.icp_value("post_comment_template", ""))
        if template:
            rendered = self._render_comment_template(template, row, topic)
            if rendered:
                return (rendered, True)
        lowered = post_context.casefold()
        if has_any(lowered, ["liquidity", "market making", "spread", "order book", "execution"]):
            comment = (
                "The execution/liquidity angle is especially relevant. I keep seeing strategy quality depend on "
                "whether the validation captures market microstructure, not only backtest PnL."
            )
        elif has_any(lowered, ["risk", "drawdown", "volatility", "leverage", "hedge"]):
            comment = (
                "The risk framing resonates. For crypto strategies, drawdown behavior and live/paper drift often "
                "matter more than the headline backtest result."
            )
        elif has_any(lowered, ["backtest", "research", "alpha", "signal", "model"]):
            comment = (
                "Useful research point. The hard part I keep coming back to is separating real signal from "
                "overfit backtest comfort before a strategy reaches production."
            )
        elif has_any(lowered, ["infra", "data", "pipeline", "api", "latency", "monitoring"]):
            comment = (
                "The infrastructure point is practical. In trading workflows, the validation layer is only useful "
                "if data, monitoring, and execution assumptions stay explicit."
            )
        else:
            comment = f"Useful perspective on {topic}. I am looking at this through the lens of strategy validation and live/paper evidence."
        return clean(comment), True

    def _render_comment_template(self, template: str, row: dict[str, str], topic: str) -> str:
        context = {
            **self._template_context(
                pick(row.get("first_name"), row.get("First Name"), row.get("first")),
                pick(row.get("last_name"), row.get("Last Name"), row.get("last")),
                clean(row.get("hook")),
            ),
            "topic": topic or clean(row.get("cs_trb_context") or row.get("context") or row.get("headline")),
            "context": clean(row.get("context") or row.get("cs_trb_context") or row.get("headline")),
        }
        return clean(template.format_map(_SafeTemplate(context)))

    def _render_connection_note(self, first_name: str, last_name: str, hook: str) -> str:
        target = clean(first_name or "there")
        product = sentence_fragment(self.config.product_description)
        if hook:
            note = (
                f"Hi {target}, I am building {product}. {hook} "
                "If this resonates, I would value a short expert reaction."
            )
        else:
            note = self.config.icp_value(
                "connection_note_template",
                "Hi {first_name}, I am working on {product_description}. "
                "Your profile seemed relevant, and I am seeking a practical perspective, not a sales call.",
            )
        # LinkedIn invitation notes have a strict character limit. Keep a
        # buffer below the limit because Linked Helper resolves variables before
        # the final send attempt.
        return trim_to_limit(self._render_template(str(note), first_name, last_name, hook), 280)

    def _render_follow_up_1(self, first_name: str, last_name: str, hook: str) -> str:
        target = clean(first_name or "there")
        product = sentence_fragment(self.config.product_description)
        if hook:
            text = (
                f"Thanks for connecting, {target}. I am testing whether this workflow is useful "
                f"from an operator perspective: {product}. Your context stood out: {hook}"
            )
        else:
            text = self.config.icp_value(
                "follow_up_1_template",
                "Thanks for connecting, {first_name}. I am building {product_description} "
                "and want a short practical check on whether this type of workflow helps real teams.",
            )
        return self._render_template(str(text), first_name, last_name, hook)

    def _render_follow_up_2(self, first_name: str, last_name: str, hook: str) -> str:
        if hook:
            text = (
                "I am keeping this review-only. What one detail would make this useful "
                "or clearly not useful for your workflow?"
            )
        else:
            text = self.config.icp_value(
                "follow_up_2_template",
                "I am keeping this review-only and would value one short critique from you, {first_name}: "
                "what part is useful, and what is noise?",
            )
        return self._render_template(str(text), first_name, last_name, hook)


class ProfileSelector:
    def __init__(self, config: PluginConfig):
        self.config = config

    def select(
        self,
        candidate_rows: list[dict[str, str]],
    ) -> list[dict[str, str]]:
        reviewed: list[dict[str, str]] = []
        threshold = int(self.config.icp_value("min_score", 8))
        max_reviewed = int(self.config.icp_value("max_reviewed", 20))
        reject_terms = self.config.score_keywords(
            "reject_terms",
            [
                "recruiter",
                "hiring",
                "hr",
                "real estate",
                "non-trading",
                "web3 marketing",
            ],
        )

        for row in candidate_rows:
            enriched = self._evaluate(row, reject_terms)
            output = dict(row)
            output["icp_score"] = str(enriched["score"])
            output["score_reasons"] = enriched["reasons"]
            output["review_note"] = enriched["reason"]
            output["reviewed_for_batch"] = "yes" if enriched["approved"] else "no"
            reviewed.append(output)

        reviewed.sort(
            key=lambda item: (
                -int(item.get("icp_score", "0")),
                clean(item.get("last_name")),
                clean(item.get("first_name")),
            )
        )

        for row in reviewed:
            if int(row["icp_score"]) < threshold:
                row["reviewed_for_batch"] = "no"

        approved_count = sum(1 for row in reviewed if row["reviewed_for_batch"] == "yes")
        if max_reviewed > 0 and approved_count > max_reviewed:
            keep_yes = 0
            for row in reviewed:
                if row["reviewed_for_batch"] == "yes":
                    keep_yes += 1
                    if keep_yes > max_reviewed:
                        row["reviewed_for_batch"] = "no"

        return reviewed

    def _evaluate(self, row: dict[str, str], reject_terms: list[str]) -> dict[str, Any]:
        text = flatten_for_match(
            row,
            "first_name",
            "last_name",
            "company",
            "position",
            "headline",
            "segment",
            "context",
            "relevance_reason",
            "about",
            "activity_notes",
        )

        if has_any(text, reject_terms):
            return {
                "score": 0,
                "reason": "reject_term",
                "reasons": "reject_term_match",
                "approved": False,
            }

        components = [
            (
                "domain",
                self.config.score_keywords(
                    "scope_keywords",
                    [
                        "crypto",
                        "quant",
                        "trading",
                        "derivatives",
                        "market making",
                        "liquidity",
                        "quantitative",
                    ],
                ),
            ),
            (
                "authority",
                self.config.score_keywords(
                    "authority_keywords",
                    [
                        "founder",
                        "ceo",
                        "co-founder",
                        "head of",
                        "director",
                        "manager",
                        "principal",
                        "partner",
                    ],
                ),
            ),
            (
                "pain",
                self.config.score_keywords(
                    "pain_keywords",
                    [
                        "backtest",
                        "drawdown",
                        "validation",
                        "risk",
                        "strategy",
                        "execution",
                        "infrastructure",
                    ],
                ),
            ),
            (
                "warm",
                self.config.score_keywords(
                    "warm_keywords",
                    [
                        "mutual",
                        "referred",
                        "warm",
                        "introduced",
                        "replied",
                        "comment",
                    ],
                ),
            ),
            (
                "relevance",
                self.config.score_keywords(
                    "relevance_keywords",
                    [
                        "crypto futures",
                        "quantitative research",
                        "trader",
                        "quant",
                        "fintech",
                        "market data",
                    ],
                ),
            ),
            (
                "buyer",
                self.config.score_keywords(
                    "buyer_keywords",
                    [
                        "investor",
                        "cto",
                        "founder",
                        "ops",
                        "operations",
                        "partner",
                    ],
                ),
            ),
        ]

        score = 0
        details = []
        for name, terms in components:
            found = any_term_map(text, terms)
            if found:
                score += 2
                details.append(f"{name}:yes")
            else:
                details.append(f"{name}:no")

        return {
            "score": score,
            "reasons": "; ".join(details),
            "approved": score >= int(self.config.icp_value("min_score", 8)),
            "reason": "approved" if score >= int(self.config.icp_value("min_score", 8)) else "below_threshold",
        }


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Safe external Linked Helper AI action scaffold")
    parser.add_argument("mode", choices=["analyze-content", "select-profiles"], help="Action stage to run")
    parser.add_argument("--config", default=str(DEFAULT_CONFIG_PATH), help="JSON config with product_description + icp")
    parser.add_argument("--campaign-dir", default=str(DEFAULT_CAMPAIGN_DIR), help="Campaign folder for default outputs")
    parser.add_argument("--dry-run", action="store_true", help="Print planned outputs without writing files")
    parser.add_argument("--enrichment-csv", default="", help="Local enrichment/profile CSV for analyze-content")
    parser.add_argument("--candidate-csv", default="", help="Local candidate CSV for select-profiles")
    parser.add_argument(
        "--custom-fields-csv",
        default="",
        help="Output draft custom-variables CSV (analyze-content). Default is in campaign dir.",
    )
    parser.add_argument(
        "--prompt-bundle-jsonl",
        default="",
        help="Output prompt JSONL bundle (analyze-content). Default is in campaign dir.",
    )
    parser.add_argument(
        "--reviewed-leads-csv",
        default="",
        help="Output reviewed leads CSV with per-profile scores (select-profiles)",
    )
    return parser.parse_args()


def run_analyze_content(args: argparse.Namespace, config: PluginConfig) -> int:
    if not args.enrichment_csv:
        raise RuntimeError("--enrichment-csv is required for analyze-content")

    campaign_dir = Path(args.campaign_dir).resolve()
    enrichment_path = Path(args.enrichment_csv).resolve()
    enrichment_rows = read_csv_rows(enrichment_path)
    if not enrichment_rows:
        raise RuntimeError(f"No rows in enrichment CSV: {enrichment_path}")

    custom_fields_path = Path(args.custom_fields_csv).resolve() if args.custom_fields_csv else campaign_dir / "lh_ai_custom_fields_draft.csv"
    prompt_bundle_path = Path(args.prompt_bundle_jsonl).resolve() if args.prompt_bundle_jsonl else campaign_dir / "lh_ai_prompt_bundle.jsonl"

    custom_rows, prompt_rows = ProfileAnalyzer(config).analyze(enrichment_rows)

    if args.dry_run:
        print("DRY_RUN analyze-content")
        print(f"input_enrichment_csv={enrichment_path}")
        print(f"config={Path(args.config).resolve()}")
        print(f"planned_custom_fields_csv={custom_fields_path}")
        print(f"planned_prompt_bundle={prompt_bundle_path}")
        print(f"planned_rows={len(custom_rows)}")
        return 0

    fieldnames = ["profile_url", "lh_id", "first_name", "last_name"] + list(config.custom_field_names().values())
    write_csv_rows(custom_fields_path, custom_rows, fieldnames)
    write_jsonl(prompt_bundle_path, prompt_rows)

    print("analyze_content_done=true")
    print(f"custom_fields_csv={custom_fields_path}")
    print(f"prompt_bundle_jsonl={prompt_bundle_path}")
    print(f"rows={len(custom_rows)}")
    print("do_not_send=true")
    return 0


def run_select_profiles(args: argparse.Namespace, config: PluginConfig) -> int:
    if not args.candidate_csv:
        raise RuntimeError("--candidate-csv is required for select-profiles")

    campaign_dir = Path(args.campaign_dir).resolve()
    candidate_path = Path(args.candidate_csv).resolve()
    candidate_rows = read_csv_rows(candidate_path)
    if not candidate_rows:
        raise RuntimeError(f"No rows in candidate CSV: {candidate_path}")

    reviewed_csv = Path(args.reviewed_leads_csv).resolve() if args.reviewed_leads_csv else campaign_dir / "lh_ai_reviewed_leads.csv"
    reviewed_rows = ProfileSelector(config).select(candidate_rows)

    if args.dry_run:
        print("DRY_RUN select-profiles")
        print(f"input_candidate_csv={candidate_path}")
        print(f"config={Path(args.config).resolve()}")
        print(f"planned_reviewed_csv={reviewed_csv}")
        print(f"planned_rows={len(reviewed_rows)}")
        return 0

    fieldnames = list(reviewed_rows[0].keys()) if reviewed_rows else [
        "profile_url",
        "first_name",
        "last_name",
        "company",
        "position",
        "segment",
        "context",
        "relevance_reason",
        "icp_score",
        "score_reasons",
        "reviewed_for_batch",
        "review_note",
    ]
    write_csv_rows(reviewed_csv, reviewed_rows, fieldnames)

    approved = sum(1 for row in reviewed_rows if row.get("reviewed_for_batch") == "yes")
    print("select_profiles_done=true")
    print(f"reviewed_leads_csv={reviewed_csv}")
    print(f"reviewed_rows={len(reviewed_rows)}")
    print(f"approved_rows={approved}")
    return 0


def main() -> int:
    args = parse_args()
    config = PluginConfig.from_json(Path(args.config).resolve())
    campaign_dir = Path(args.campaign_dir)
    campaign_dir.mkdir(parents=True, exist_ok=True)

    if args.mode == "analyze-content":
        return run_analyze_content(args, config)
    if args.mode == "select-profiles":
        return run_select_profiles(args, config)
    raise RuntimeError(f"Unknown mode: {args.mode}")


if __name__ == "__main__":
    raise SystemExit(main())
