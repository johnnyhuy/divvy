# Transaction review

Run `divvy-review` after installing the package or use the module directly.
Use a dedicated private database, defaulting to the ignored
`local-data/review.sqlite3` under the working directory. Portfolio keys
scope queries within this file. They provide no access control or encryption.

```sh
echo '{"amount":"20.00","currency":"USD"}' | python -m divvy_review --portfolio demo stage batch7:4 missing_fx
echo '{"fx":"0.65"}' | python -m divvy_review --portfolio demo correct batch7:4 0
python -m divvy_review --portfolio demo confirm batch7:4 1
python -m divvy_review --portfolio demo confirmed
python -m divvy_review --portfolio demo undo batch7:4 2
python -m divvy_review --portfolio demo dismiss batch7:4 3
python -m divvy_review --portfolio demo history batch7:4
```

Call `divvy_review.review(portfolio, action, *, db=..., source=..., kind=..., data=..., revision=...)`
with the same fields. Supply a stable source reference including import and row.
The importer supplies the reason (duplicate, missing_fx, unmatched_cash, income
or adjustment). Stage and correct read a non-empty JSON object of non-empty
strings from stdin. Keep decimal amounts as strings. Correct merges fields
and remains pending. Confirmation requires positive finite fx for missing_fx
or whenever fx is supplied. Other fields are opaque to this queue.

A write returns one snapshot like

```json
{"portfolio":"demo","source":"batch7:4","kind":"missing_fx","data":{"amount":"20.00","currency":"USD"},"status":"pending","revision":0,"parent":null,"action":"stage"}
```

Corrections also return patch. Use the latest revision for each decision.
Undo appends a revision restoring the preceding state via parent, stopping
at the original pending import. Undo a confirmation or dismissal before
editing again. Identical imports preserve the current state. Immediate
decision retries return the same revision. Changed imports and stale writes
fail. Domain errors raise ValueError or return JSON {"error":"..."} on
stderr with exit 2. Argument syntax errors use argparse.

List all current snapshots with `list`, or one source's revisions with
`history SOURCE`. Only `confirmed` returns the array for downstream use.
Replace the downstream selection on refresh so undo removes a prior approval.
Validate each payload against its destination schema before use. No command
writes the portfolio, CSV or tax reports.
