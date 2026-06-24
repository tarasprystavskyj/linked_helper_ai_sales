# Linked Helper AI Sales Toolkit

Local tooling for building review-first Linked Helper outreach workflows with AI-assisted personalization.

This is not a native Linked Helper plugin. It is an external local toolkit that can:

- export/import Linked Helper campaign settings through the desktop UI;
- receive `Send person to webhook` payloads from Linked Helper;
- generate campaign custom variables from profile/webhook context;
- import those variables back into Linked Helper;
- prepare profile import CSVs and campaign artifacts.

## Risk Notice

Using LinkedIn automation can get your LinkedIn, Sales Navigator, or Linked Helper account restricted, suspended, banned, rate-limited, or reviewed. This project is not affiliated with LinkedIn, Microsoft, or Linked Helper.

You use this software at your own risk. The maintainers provide no warranty, no guarantee of deliverability, no compliance advice, and accept no responsibility for account loss, business loss, legal claims, platform penalties, or data-protection violations caused by your use.

Read [DISCLAIMER.md](DISCLAIMER.md) before running anything.

## Safety Model

The intended operating model is conservative:

- prepare and review campaigns before launch;
- keep batches small;
- personalize messages from consent-safe, available context;
- stop on replies, opt-outs, errors, warnings, or platform limits;
- do not bypass CAPTCHAs, login checks, rate limits, or platform controls;
- do not publish or commit real leads, webhook payloads, exports, screenshots, cookies, sessions, or local databases.

## Requirements

- Windows with Linked Helper desktop installed.
- Python 3.11+.
- Playwright for UI automation:

```powershell
python -m pip install playwright
python -m playwright install chromium
```

Set environment variables for your local Linked Helper install:

```powershell
$env:LH_DB_PATH="$env:APPDATA\linked-helper\Partitions\<your-linked-helper-partition>\lh.db"
$env:LH_DEVTOOLS_PORT_FILE="$env:APPDATA\linked-helper\DevToolsActivePort"
```

Do not commit these values.

## Typical Flow

1. Export a known-good campaign settings CSV:

```powershell
python scripts\export_lh_campaign_settings_readonly.py --campaign-id 123 --out exports\source_campaign_settings.csv
```

2. Build or edit a campaign artifact locally.

3. Import a campaign through Linked Helper UI:

```powershell
python scripts\lh_campaign_import.py ^
  --campaign-name "My AI bridge campaign" ^
  --campaign-settings-csv exports\source_campaign_settings.csv ^
  --skip-people ^
  --skip-custom-fields
```

4. Add reviewed profiles through Linked Helper or a reviewed CSV.

5. Start the local webhook server:

```powershell
python scripts\lh_ai_webhook_server.py ^
  --port 8788 ^
  --campaign-dir campaigns\my_campaign ^
  --config examples\campaigns\jobapply_ai_hiring_automation\ai_plugin_config.example.json ^
  --inbox-dir campaigns\my_campaign\webhook_inbox ^
  --auto-import-custom-fields ^
  --auto-import-campaign-id 123 ^
  --auto-import-expected-people 25
```

6. Start the campaign manually in Linked Helper only after you accept the risk and have reviewed the audience and message copy.

## Important Limits

This project does not:

- provide a Linked Helper extension SDK;
- bypass LinkedIn or Linked Helper controls;
- read cookies, browser profile files, passwords, or private sessions;
- guarantee that Linked Helper import/export internals will stay compatible;
- make automated outreach compliant by default.

## Repository Hygiene

Public examples are templates only. Real campaign outputs are intentionally ignored by `.gitignore`.

Before publishing changes, scan for sensitive data:

```powershell
rg -n "linkedin\.com/(in|sales/lead)|@|cookie|token|secret|password|webhook_inbox|person_events" -S .
```

## License

No license has been applied yet. See [LICENSE_RECOMMENDATION.md](LICENSE_RECOMMENDATION.md).

Recommended direction: AGPL-3.0 for community development plus a later commercial dual license for hosted, agency, or proprietary use.
