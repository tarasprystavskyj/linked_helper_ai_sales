# Gate Conversion Analytics

This workspace tracks outreach conversion as local analytics, not as another
Linked Helper outreach action.

## Gate 0

Gate 0 means that a lead accepted the LinkedIn connection request.

The current best measurement is:

- `InvitePerson` successful results: denominator.
- `FilterContactsOutOfMyNetwork` successful results: Linked Helper's automated
  acceptance signal after the invite step.
- Manual accepted profile URLs supplied by the operator: confirmation signal
  when Linked Helper has not completed the filter step yet.

The analytics script reads `lh.db` in SQLite read-only mode and writes snapshots
under `analytics/gate0/`. That folder is git-ignored because it can contain lead
identifiers.

## Usage

Run a snapshot for the active campaigns:

```powershell
python scripts\lh_gate0_conversion_stats.py `
  --campaign-id 7 `
  --campaign-id 10 `
  --campaign-id 11 `
  --accepted-url "https://www.linkedin.com/in/PROFILE_KEY"
```

For several manual acceptances, put one URL or profile key per line in a local
text file and run:

```powershell
python scripts\lh_gate0_conversion_stats.py `
  --campaign-id 7 `
  --campaign-id 10 `
  --campaign-id 11 `
  --accepted-url-file analytics\gate0\manual_acceptances.txt `
  --redact-manual-keys
```

Outputs:

- `analytics/gate0/latest.json`
- `analytics/gate0/gate0_conversion_YYYYMMDD_HHMMSS.json`
- `analytics/gate0/gate0_conversion_history.csv`

## Where This Belongs In The Campaign

Do not add analytics as a message-sending action. It should not affect the
recipient-facing flow.

The campaign should keep the existing `FilterContactsOutOfMyNetwork` step after
the invite and post-engagement steps. The analytics script treats that step as
the automated gate-0 measurement point. If this becomes a product feature, wrap
the script as a background dashboard/cron job that reads Linked Helper state and
stores metrics outside Linked Helper's message sequence.
