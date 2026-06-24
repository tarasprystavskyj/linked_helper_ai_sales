# Contributing

Contributions are welcome, especially around safer review workflows, better message quality, clearer docs, tests, and generic plugin scaffolding.

## Do Not Contribute Sensitive Data

Never open a pull request containing:

- real leads, names, profile URLs, emails, phone numbers, or exported profile files;
- webhook payloads or `person_events.jsonl`;
- screenshots with visible account, profile, or campaign data;
- cookies, browser profile files, session files, tokens, passwords, `.env`, local databases, or API keys;
- private Linked Helper partition paths from your machine.

## Safety Rules

Do not contribute code that:

- bypasses CAPTCHAs, login checks, anti-abuse controls, or rate limits;
- hides automation from platforms;
- scrapes private data by reading browser/session storage;
- starts mass outreach without an explicit review gate;
- ignores opt-outs, replies, or platform errors.

## Development Notes

Keep scripts local-first and explicit. Prefer dry-run modes, clear logs, and small auditable inputs.

If you add a new campaign example, make it synthetic or template-only.

