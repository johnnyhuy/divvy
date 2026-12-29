# Shared core and local storage proposal

For #29 and clients #17, #18 and #19. This specifies a future local call,
not a deployed endpoint. The hosted client would need a locally packaged
engine. Uploading trades to a remote calculator would break this design.

## report v1

Pass one UTF-8 JSON object per call. All fields shown are required and
objects are closed. Reject unknown versions before import. Changes to
fields, defaults, CSV semantics or calculation policy require a new version.
Keep the v1 reader and fixtures for existing clients.

```json
{"version":1,"operation":"report","fy":2026,"csv":"code,market,name,date,type,qty,price,currency,brokerage,brokerage_currency,fx_rate\nSYNA,ASX,Synthetic,2024-01-01,Buy,1,100,AUD,0,AUD,1\nSYNB,ASX,Synthetic,2025-08-01,Buy,1,100,AUD,0,AUD,1\nSYNC,ASX,Synthetic,2025-09-01,Buy,1,4000,AUD,0,AUD,1\nSYNB,ASX,Synthetic,2026-01-15,Sell,1,6520.49,AUD,0,AUD,1\nSYNA,ASX,Synthetic,2026-02-15,Sell,1,3679.51,AUD,0,AUD,1\nSYNC,ASX,Synthetic,2026-03-15,Sell,1,2000.00,AUD,0,AUD,1\n"}
```

Version is integer 1, operation the literal string "report". fy is an integer
1001 through 9999 naming the year ending 30 June. csv is a non-empty string
in the existing synthetic demo layout (see [sample](../samples/demo-trades.synthetic.csv)).
Include prior acquisitions and preserve row order. Use
divvy_ui.csv_import.load_trades_from_csv_text then divvy_ui.report.build_report
with FIFO, zero opening losses and 0.5 discount. No paths or credentials.

Success projects the following report fields plus version. fy echoes the
request. warnings is an array of local-only strings. eofy labels are finite
AUD Decimal strings (exponent allowed, scale insignificant), respectively
total gains, net gain and losses carried forward. Never round for transport.

```json
{"version":1,"fy":2026,"warnings":[],"eofy":{"label_18h":"10000.00","label_18a":"6210.24","label_18v":"0"}}
```

Failure returns only the responder version and a string error code.
Use unsupported_version for other integer versions, invalid_request for
malformed envelopes and invalid_trades for import or trade validation
failures. Return no partial result, raw rows, file names or exception text.

```json
{"version":1,"error":"invalid_trades"}
```

## Offline lifecycle

Each device owns an encrypted workspace in IndexedDB on web or app-private
SQLite on native platforms. Generate a random workspace key locally. Keep
only opaque IDs, schema version and revision pointers outside ciphertext.
Validate imports in memory, then atomically commit an immutable encrypted
snapshot of the ordered source rows and settings with its parent revision
and new head. Reject stale writes. Rebuild reports locally from that head.
Migrate a copy transactionally and retain the old head on failure. Refuse
newer storage schemas. Offer encrypted export and tested restore before
browser eviction or device loss. Local deletion removes snapshots and keys.

## Optional end-to-end sync

Default off means no account, network calls or pending uploads. After
explicit opt-in, enrol a device with a separate sync token. Use an audited
AEAD library with a fresh nonce per encryption and authenticate workspace,
schema, revision and parent IDs as associated data. Send ciphertext over TLS.
The service sees account, opaque revision metadata, sizes and timing.
It never receives plaintext or unwrapped keys. Verify before applying,
reject rollback behind a known head and keep the local copy on failure.
First restore needs a trusted checkpoint to detect stale history.

Queue committed revisions locally while enabled. Retry by revision ID with
compare-and-swap on the remote head. On divergence preserve both branches
and require local reconciliation and recalculation before publishing a new
head. Propagate deletion as an authenticated tombstone. Disabling sync stops
transfers, clears the queue and revokes the token when online. Remote purge
is separate and cannot erase copies already downloaded.

Wrap the workspace key with a high-entropy recovery key held offline by
the user. Transfer only the wrapped key to a new device and unwrap locally.
Losing every unlocked device and recovery key makes data unrecoverable.
On device removal revoke access, rotate the workspace and recovery keys
and re-encrypt retained data. Previously exposed copies remain exposed.

## Credential boundaries

- Web keeps tokens and unlocked keys in memory only. Require unlock after
  reload. Persist only encrypted content and wrapped keys. No plaintext
  secrets in cookies, local/session storage, IndexedDB or service worker
  caches. Isolate the origin and restrict scripts because injected code
  can read unlocked data (see [OWASP](https://cheatsheetseries.owasp.org/cheatsheets/HTML5_Security_Cheat_Sheet.html)).
- iOS stores tokens and workspace keys in [Keychain](https://developer.apple.com/documentation/security/keychain-services)
  with when-unlocked, this-device-only access and synchronisation disabled.
- Desktop uses macOS Keychain, Windows Credential Manager or Linux Secret
  Service. If unavailable, fail closed or require session-only unlock.
- Clear in-memory secrets on lock and remove stored credentials on sign-out.
  Never put credentials or personal data in Git, logs, telemetry or fixtures.

The current Python CSV loader stages a temporary file. The contract tests
use synthetic data only. Future clients must replace that staging with an
in-memory reader before claiming encrypted-only persistence.
