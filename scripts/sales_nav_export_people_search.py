# -*- coding: utf-8 -*-
"""Export visible Sales Navigator people search results to a local CSV.

This helper connects to an already-open browser over CDP, opens a Sales
Navigator people search, reads only visible result-card text and lead links, and
writes a campaign-scoped CSV. It does not read cookies, browser storage, secrets,
LinkedIn private APIs, or send/start any campaign.
"""

from __future__ import annotations

import argparse
import csv
import re
import sys
from pathlib import Path
from urllib.parse import quote, urljoin

from playwright.sync_api import Error as PlaywrightError
from playwright.sync_api import TimeoutError as PlaywrightTimeoutError
from playwright.sync_api import sync_playwright


if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")


CARD_SELECTORS = [
    "li.artdeco-list__item",
    "li[data-test-search-result]",
    "div[data-view-name='search-results-entity']",
    "div:has(a[href*='/sales/lead/'])",
]


def clean(text: object) -> str:
    return " ".join(str(text or "").replace("\xa0", " ").split()).strip()


def split_name(name: str) -> tuple[str, str]:
    parts = clean(name).split()
    if not parts:
        return "", ""
    if len(parts) == 1:
        return parts[0], ""
    return parts[0], " ".join(parts[1:])


def search_url_from_keywords(keywords: str) -> str:
    # Sales Navigator stores the query tuple as a URL-encoded value, with the
    # keywords value encoded inside that tuple.
    encoded_keywords = quote(keywords, safe="")
    query = f"(spellCorrectionEnabled:true,keywords:{encoded_keywords})"
    return "https://www.linkedin.com/sales/search/people?query=" + quote(query, safe="")


def lead_href(card) -> str:
    links = card.locator("a[href*='/sales/lead/']")
    for index in range(links.count()):
        try:
            href = links.nth(index).get_attribute("href", timeout=1_000)
        except PlaywrightError:
            continue
        if href and "/sales/lead/" in href:
            return urljoin("https://www.linkedin.com", href.split("?", 1)[0])
    return ""


def lead_name(card, text: str) -> str:
    links = card.locator("a[href*='/sales/lead/']")
    for index in range(links.count()):
        try:
            value = clean(links.nth(index).inner_text(timeout=1_000))
        except PlaywrightError:
            continue
        if value and len(value) <= 80 and not value.casefold().startswith(("view ", "open ")):
            return value
    match = re.search(r"\bAdd\s+(.+?)\s+to selection\b", text)
    if match:
        return clean(match.group(1))
    match = re.search(r"^(.+?)\s+(?:1st|2nd|3rd)\s+degree\b", text)
    if match:
        return clean(match.group(1))
    return clean(text[:80])


def extract_position(text: str, name: str) -> str:
    value = clean(text)
    if " to selection " in value:
        value = value.split(" to selection ", 1)[1]
    if value.startswith(name):
        value = value[len(name) :].strip()
    value = re.sub(
        r"^(?:is online\s+)?(?:1st|2nd|3rd)\s+degree connection(?: and LinkedIn premium member)?\s*·?\s*(?:1st|2nd|3rd)?\s*",
        "",
        value,
        flags=re.I,
    )
    for marker in [
        " About:",
        " Experience:",
        " Message",
        " Save",
        " Add note",
        " Posted",
        " View profile",
    ]:
        if marker in value:
            value = value.split(marker, 1)[0].strip()
    return value[:260]


def visible_cards(page):
    viewport = page.viewport_size or {"height": 900}
    for selector in CARD_SELECTORS:
        cards = page.locator(selector)
        try:
            count = cards.count()
        except PlaywrightError:
            continue
        if count < 1:
            continue
        result = []
        for index in range(count):
            card = cards.nth(index)
            try:
                box = card.bounding_box(timeout=700)
            except PlaywrightError:
                box = None
            if not box:
                continue
            if box["height"] < 40 or box["width"] < 250:
                continue
            if box["y"] + box["height"] < 80 or box["y"] > viewport["height"] - 20:
                continue
            result.append(card)
        if result:
            return result
    return []


def is_in_scope(text: str, include_terms: list[str], reject_terms: list[str]) -> tuple[bool, str]:
    lowered = text.casefold()
    rejected = [term for term in reject_terms if term and term.casefold() in lowered]
    if rejected:
        return False, "reject:" + ",".join(rejected[:4])
    hits = [term for term in include_terms if term and term.casefold() in lowered]
    if len(hits) >= 1:
        return True, "include:" + ",".join(hits[:5])
    return False, "no include term"


def infer_segment(text: str, campaign_key: str) -> str:
    lowered = text.casefold()
    if campaign_key == "jobapply":
        if "investor" in lowered or "vc" in lowered or "venture" in lowered:
            return "future_of_work_hrtech_investor"
        if "job board" in lowered or "marketplace" in lowered:
            return "job_board_talent_marketplace"
        if "reskilling" in lowered or "bootcamp" in lowered or "career" in lowered:
            return "reskilling_bootcamp_career_services"
        return "hrtech_recruiting_automation_founder"
    if "ecommerce" in lowered or "retention" in lowered:
        return "ecommerce_retention"
    if "customer success" in lowered:
        return "saas_customer_success"
    if "crm" in lowered or "revops" in lowered or "revenue operations" in lowered:
        return "crm_sales_automation"
    if "agency" in lowered or "lifecycle" in lowered:
        return "lifecycle_agency_partner"
    return "saas_revops"


def context_from_text(text: str, campaign_key: str) -> str:
    lowered = text.casefold()
    phrases = (
        [
            "ai recruiting",
            "hr tech",
            "job board",
            "career platform",
            "talent marketplace",
            "reskilling",
            "outplacement",
            "future of work",
        ]
        if campaign_key == "jobapply"
        else [
            "revenue operations",
            "revops",
            "crm automation",
            "customer success",
            "lifecycle marketing",
            "retention",
            "ecommerce",
            "sales automation",
        ]
    )
    for phrase in phrases:
        if phrase in lowered:
            return phrase
    return "visible profile context matched campaign ICP"


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser()
    parser.add_argument("--keywords", required=True)
    parser.add_argument("--campaign-key", choices=["jobapply", "telegram"], required=True)
    parser.add_argument("--cdp-url", required=True)
    parser.add_argument("--output", required=True)
    parser.add_argument("--max-leads", type=int, default=12)
    parser.add_argument("--max-scroll-rounds", type=int, default=8)
    parser.add_argument("--include-terms", required=True, help="Comma-separated terms; at least one must match card text.")
    parser.add_argument("--reject-terms", default="", help="Comma-separated terms that reject a card.")
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    if args.max_leads < 1 or args.max_leads > 30:
        raise SystemExit("--max-leads must be between 1 and 30")

    include_terms = [clean(x) for x in args.include_terms.split(",") if clean(x)]
    reject_terms = [clean(x) for x in args.reject_terms.split(",") if clean(x)]
    search_url = search_url_from_keywords(args.keywords)
    output = Path(args.output)
    rows_by_url: dict[str, dict[str, str]] = {}

    with sync_playwright() as p:
        browser = p.chromium.connect_over_cdp(args.cdp_url)
        context = browser.contexts[0]
        try:
            page = context.new_page()
        except PlaywrightError:
            pages = list(context.pages)
            page = next((item for item in pages if "linkedin.com/sales" in (item.url or "").casefold()), None)
            if page is None:
                page = next((item for item in pages if "linkedin.com" in (item.url or "").casefold()), None)
            if page is None:
                raise RuntimeError("CDP does not allow new tabs and no existing LinkedIn/Sales Navigator page was found")
        page.goto(search_url, wait_until="domcontentloaded", timeout=60_000)
        try:
            page.wait_for_load_state("networkidle", timeout=15_000)
        except PlaywrightTimeoutError:
            pass

        for _round in range(args.max_scroll_rounds + 1):
            for card in visible_cards(page):
                if len(rows_by_url) >= args.max_leads:
                    break
                try:
                    text = clean(card.inner_text(timeout=2_000))
                except PlaywrightError:
                    continue
                url = lead_href(card)
                if not url or url in rows_by_url:
                    continue
                ok, reason = is_in_scope(text, include_terms, reject_terms)
                if not ok:
                    continue
                name = lead_name(card, text)
                first, last = split_name(name)
                position = extract_position(text, name)
                rows_by_url[url] = {
                    "first_name": first,
                    "last_name": last,
                    "profile_url": url,
                    "company": "",
                    "position": position,
                    "segment": infer_segment(text, args.campaign_key),
                    "context": context_from_text(text, args.campaign_key),
                    "relevance_reason": reason,
                    "source_keywords": args.keywords,
                }
            if len(rows_by_url) >= args.max_leads:
                break
            page.mouse.wheel(0, 850)
            page.wait_for_timeout(1800)
        # Do not close a reused Linked Helper / Sales Navigator page. The user
        # owns that browser session.

    output.parent.mkdir(parents=True, exist_ok=True)
    fields = [
        "first_name",
        "last_name",
        "profile_url",
        "company",
        "position",
        "segment",
        "context",
        "relevance_reason",
        "source_keywords",
    ]
    with output.open("w", newline="", encoding="utf-8-sig") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows_by_url.values())

    print(f"search_url={search_url}")
    print(f"rows={len(rows_by_url)}")
    print(f"output={output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
