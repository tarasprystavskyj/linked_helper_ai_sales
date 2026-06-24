# Security Policy

This project handles workflows that may touch personal data and local automation state. Treat every local export as sensitive.

## Reporting

Open a GitHub issue for non-sensitive security concerns. Do not paste secrets, real leads, cookies, database contents, or private webhook payloads into public issues.

## Data Handling

Recommended practices:

- keep real exports outside the repository;
- encrypt backups if they contain personal data;
- delete webhook payloads after they are no longer needed;
- keep `.env` and Linked Helper database paths local;
- review generated messages before using them in outreach.

## Scope

The project does not ask for LinkedIn credentials and should not read browser profile files or cookies. If a contribution introduces that behavior, it should be rejected.

