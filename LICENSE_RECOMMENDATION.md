# License Recommendation

The repository is currently licensed under **AGPL-3.0**.

## Practical Recommendation

Keep **AGPL-3.0** for the public repository, then add a paid commercial license later if companies or agencies want to embed the toolkit in proprietary systems.

Why:

- it keeps community improvements open;
- it discourages a competitor from taking the public work private without contributing back;
- it still allows a dual-license commercial path;
- it fits a local-plus-service architecture where hosted or networked versions should share source changes.

## Tradeoffs

AGPL-3.0 is less permissive than MIT or Apache-2.0. Some companies avoid AGPL dependencies. If the top priority is maximum adoption and inbound contributions, Apache-2.0 is easier for companies. If the top priority is protecting the project from closed-source resale, AGPL-3.0 is stronger.

## Suggested Path

1. Keep the repo public under AGPL-3.0.
2. Add a commercial-license option when there is paid demand.
3. Add a simple Developer Certificate of Origin or CLA before accepting larger outside contributions.
4. Later, offer a commercial license for agencies, hosted deployments, private forks, and support.

## Market Positioning

This is not yet a polished SaaS product. It is closer to a local power-user toolkit for people already using Linked Helper and willing to accept account risk.

Possible pricing if packaged:

- open-source/community edition: free;
- local pro toolkit: $29-$99 per month;
- agency/operator edition with setup support: $199-$499 per month;
- custom implementation/support: $1,000-$5,000 per setup;
- commercial private license: negotiated case by case.

The main valuation discount is platform risk. LinkedIn automation is useful, but every buyer will price in account-ban risk, support burden, and fragility when LinkedIn or Linked Helper changes UI or internal formats.
