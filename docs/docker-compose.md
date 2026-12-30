# Self-hosting divvy with Docker Compose

Run the divvy UI and CLI calculator in a hardened local container with a named
persistent volume (`/data`) and built-in healthcheck.

**Privacy and synthetic data.** Keep real trade exports, `loss-carryforward.json`,
`.env` files, backups, and secrets outside this repository. All examples below
use the labelled synthetic demo CSV (`samples/demo-trades.synthetic.csv`).

## Quick start (synthetic demo)

```sh
# Optional: copy the example env file for local overrides (.env is gitignored)
cp .env.example .env

# Build and start divvy bound to 127.0.0.1:8765
docker compose up -d --build

# Confirm the container is healthy
docker compose ps
curl -fsS http://127.0.0.1:8765/api/health
```

Open `http://127.0.0.1:8765/` and click **Load synthetic demo** to view
holdings, CGT summary, historical cost, and EOFY labels (`18H`, `18A`, `18V`).

To stop the container while keeping the persistent volume intact:

```sh
docker compose down
```

Avoid `docker compose down -v` unless you intentionally want to destroy the
`divvy_data` volume.

## Configuration and secrets

Copy `.env.example` to `.env` (gitignored) to override defaults:

| Variable | Default | Purpose |
| --- | --- | --- |
| `DIVVY_BIND_ADDRESS` | `127.0.0.1` | Host interface published by Compose. Keep `127.0.0.1` unless fronting divvy with an authenticated TLS reverse proxy. |
| `DIVVY_PORT` | `8765` | Host port mapped to container port `8765`. |
| `DIVVY_IMAGE` | `divvy:local` | Local image tag built by Compose. |
| `TZ` | `Australia/Melbourne` | Container timezone for logs and timestamps. |

### Network and container hardening

- Direct host runs (`python3 -m divvy_ui`) still enforce `127.0.0.1` / `localhost`
  binding by default.
- Inside the container, `compose.yml` sets `DIVVY_HOST=0.0.0.0` and
  `DIVVY_ALLOW_NON_LOCAL=1` only so Docker port forwarding can reach the server,
  while publishing strictly on host `127.0.0.1:${DIVVY_PORT}` by default.
- The container runs as non-root user `divvy` (`10001:10001`), with a read-only
  root filesystem (`read_only: true`), dropped Linux capabilities
  (`cap_drop: [ALL]`), `no-new-privileges:true`, an init process, and a 16 MiB
  ephemeral `/tmp` tmpfs for transient CSV import parsing.

### Secrets hygiene

`divvy` core is offline and file-first; it requires no broker credentials or
API keys.

- Never commit `.env`, `secrets/`, `backups/`, or real financial exports to git.
- `.gitignore` and `.dockerignore` exclude `.env`, `.env.*` (except
  `.env.example`), `secrets/`, `backups/`, and all CSV/XLSX files except
  `samples/demo-trades.synthetic.csv`.
- If you later place divvy behind an authenticating reverse proxy or enable
  optional external connectors, supply secrets via host environment variables,
  an untracked `.env`, Docker Compose `secrets`, or an external secret manager
  (such as 1Password, HashiCorp Vault, or SOPS).

## Persistent volume (`/data`)

`compose.yml` mounts the named volume `divvy_data` at `/data` (owned by
UID/GID `10001`). Store private working files there — such as `trades.csv`,
`loss-carryforward.json`, `income.csv`, `parcel-picks.csv`, or exported parcel
reports.

Run CLI tools against `/data` inside the running container (example using the
bundled synthetic sample):

```sh
docker compose exec divvy cgt /app/samples/demo-trades.synthetic.csv \
  --fy 2026 --loss-state /data/loss-carryforward.json
```

Files written to `/data` survive container recreation:

```sh
docker compose up -d --force-recreate
docker compose exec divvy ls -la /data
```

## Healthcheck

Both `Dockerfile` and `compose.yml` run `python -m divvy_ui.healthcheck`,
which requests `http://127.0.0.1:${DIVVY_PORT}/api/health` inside the container:

- Returns HTTP `200` with `{"ok": true, "bind": "non-local", "data_dir_ready": true, ...}`
  when the HTTP server responds and `/data` exists and is writable.
- Returns HTTP `503` with `{"ok": false, "data_dir_ready": false, ...}` if
  `/data` is missing or read-only.

Inspect container health status:

```sh
docker compose ps
docker inspect --format '{{.State.Health.Status}}' "$(docker compose ps -q divvy)"
```

## Backup and restore

Store backups outside the git checkout and encrypt them (for example with `age`
or `gpg`) before copying to off-host storage.

### 1. Identify the volume name

Because `compose.yml` sets top-level `name: divvy`, the default Compose volume
name is `divvy_divvy_data` (or `<project>_divvy_data` when overriding with
`docker compose -p <project>`):

```sh
VOLUME_NAME="$(docker volume ls -q \
  --filter label=com.docker.compose.volume=divvy_data \
  --filter label=com.docker.compose.project=divvy)"
echo "$VOLUME_NAME"
```

If you ran Compose with `-p <project>`, replace `divvy` with `<project>` (the
volume name is `<project>_divvy_data`).

### 2. Back up the persistent volume

Stop the service briefly for a clean snapshot, archive `/data` using the local
`divvy:local` image (no extra image pull required), record a SHA-256 checksum,
and restart:

```sh
BACKUP_DIR="${HOME}/divvy-backups"
mkdir -p "$BACKUP_DIR"
STAMP="$(date -u +%Y%m%dT%H%M%SZ)"
ARCHIVE="divvy-data-${STAMP}.tar.gz"

docker compose stop divvy

docker run --rm --user 0:0 \
  -v "${VOLUME_NAME}:/source:ro" \
  -v "${BACKUP_DIR}:/backup" \
  divvy:local \
  sh -c "tar -C /source --numeric-owner -czpf '/backup/${ARCHIVE}' . && cd /backup && sha256sum '${ARCHIVE}' > '${ARCHIVE}.sha256'"

docker compose start divvy
```

### 3. Restore to a fresh volume and verify

Always test a restore into a **new** volume first so existing volumes are never
overwritten before verification:

```sh
RESTORE_VOL="divvy_restore_verify"
docker volume create "$RESTORE_VOL"

# Verify archive checksum and extract preserving ownership (10001:10001)
docker run --rm --user 0:0 \
  -v "${BACKUP_DIR}:/backup:ro" \
  -v "${RESTORE_VOL}:/target" \
  divvy:local \
  sh -c "cd /backup && sha256sum -c '${ARCHIVE}.sha256' && tar -C /target --numeric-owner -xzpf '/backup/${ARCHIVE}' && chown -R 10001:10001 /target && chmod 0750 /target"
```

Compare file hashes between the original volume and the restored volume:

```sh
docker run --rm --user 0:0 -v "${VOLUME_NAME}:/v:ro" divvy:local \
  sh -c "cd /v && find . -type f | sort | xargs -r sha256sum" > /tmp/orig.sha256

docker run --rm --user 0:0 -v "${RESTORE_VOL}:/v:ro" divvy:local \
  sh -c "cd /v && find . -type f | sort | xargs -r sha256sum" > /tmp/restored.sha256

diff -u /tmp/orig.sha256 /tmp/restored.sha256
```

Start an isolated container against the restored volume on an alternate
localhost port to verify `/api/health` and CLI calculations:

```sh
docker run -d --name divvy-restore-check \
  --read-only --cap-drop ALL --security-opt no-new-privileges:true \
  --tmpfs /tmp:size=16m,noexec,nosuid,nodev \
  -p 127.0.0.1:18765:8765 \
  -v "${RESTORE_VOL}:/data" \
  divvy:local

curl -fsS http://127.0.0.1:18765/api/health
docker exec divvy-restore-check ls -la /data
```

When the verification drill is complete, remove only the temporary check
container and disposable restore volume:

```sh
docker rm -f divvy-restore-check
docker volume rm "$RESTORE_VOL"
rm -f /tmp/orig.sha256 /tmp/restored.sha256
```
