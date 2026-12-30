# Reconcile investment cash

Keep both CSVs under ignored local-data/. Run from the checkout with
`python -m cash` or use the installed command.

```sh
divvy-cash local-data/ledger.csv --portfolio A --statement local-data/statement.csv
```

Supply the complete history from zero, including any opening deposit.
Omit --statement for balances alone. The synthetic ledger below moves
AUD 25 from broker to reserve and reverses that transfer.

```csv
portfolio,reference,date,account,currency,kind,amount,target
A,D,2026-01-01,broker,AUD,deposit,100,
A,T,2026-01-02,broker,AUD,transfer,-25,reserve
A,R,2026-01-03,broker,AUD,reversal,,T
```

Use one stable reference per portfolio event across all sources. Duplicate
references fail. Different references represent distinct events, so record
each settlement or income payment once using its actual cash date. For a
net settlement omit fees already included. Amounts accept up to 15 whole
digits and two fractional digits. Use positive deposit, interest and income,
negative withdrawal and fee, and signed settlement (negative buy, positive
sale). Use three uppercase currency letters. Transfers debit the source and
credit the target account in the same currency. A reversal names a preceding
original reference once, with its source account and currency, a blank
amount and a date on or after the original. It undoes all legs.

The corresponding synthetic statement includes both accounts.

```csv
portfolio,reference,date,account,currency,amount
A,D,2026-01-01,broker,AUD,100
A,T,2026-01-02,broker,AUD,-25
A,T,2026-01-02,reserve,AUD,25
A,R,2026-01-03,broker,AUD,25
A,R,2026-01-03,reserve,AUD,-25
```

Expect broker AUD 100.00 and reserve AUD 0.00. Statement rows only
verify ledger entries. Match by account, currency and reference within
the selected portfolio, then compare date and signed amount exactly.
Exit 0 means success, 1 flags missing, unexpected or mismatched entries,
and 2 indicates invalid input. Neither file is modified.
