# Publication Checklist

Run this before pushing public changes:

```powershell
git status -sb
rg -n "linkedin\.com/(in|sales/lead)|@|cookie|token|secret|password|webhook_inbox|person_events|C:\\Users" -S .
```

Confirm:

- no real leads;
- no exports;
- no screenshots;
- no local databases;
- no command-line secrets;
- no personal Linked Helper partition ids;
- no private webhook payloads.

