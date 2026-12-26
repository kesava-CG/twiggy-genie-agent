# Deployment

This document describes a single-origin deployment. It does not create hosting resources. Provision a host only after explicit approval.

## Target shape

- One FastAPI process, one worker
- React production build served by that process
- Managed PostgreSQL
- HTTPS public origin
- Sarvam 105B as the explicit provider
- Secrets stored only in the host environment

Render is the preferred candidate. Do not create a Render service, database, or paid resource until that choice is approved.

## Build

```powershell
python -m pip install -r requirements.txt
cd frontend
npm ci
npm run build
cd ..
```

The official dataset and its archive are not stored in git. Download the archive during the host build and leave it beside the application:

https://d2ufls9ug2ki79.cloudfront.net/uploaded/1797832421911-twiggy_genie_v1.zip

```powershell
Invoke-WebRequest -Uri "https://d2ufls9ug2ki79.cloudfront.net/uploaded/1797832421911-twiggy_genie_v1.zip" -OutFile .\1797832421911-twiggy_genie_v1.zip
```

Archive SHA-256:

`C05D33D4D9099778D618B759B38C6C995690047E83B50CB12BA56AD35CE5C68F`

`scripts/release.py` verifies that archive hash before extraction, extracts only the expected files under `twiggy_genie_v1`, and then checks these file hashes:

- `restaurants.json`: `4B5456C2FC5D90E8F641A93BF0ED376503597E3EAB25F3B7B5B1142235EAED08`
- `dishes.json`: `C83E1DEA36BC499CC46E5B01205694A7C3315D16720AB6CAEA08B3ED15B15C23`
- `intents.json`: `9135AEE90A94CC974C912253203610D96D07E3C94F9AFA4B1B42BD012DF0A2BC`

## Release

Set the production environment variables from `ENVIRONMENT.md`, then run:

```powershell
python scripts\release.py
```

The release command:

1. Verifies the official archive SHA-256 before extraction
2. Extracts the archive safely into `twiggy_genie_v1`, rejecting path traversal and unexpected file locations
3. Verifies the official SHA-256 of `restaurants.json`, `dishes.json`, and `intents.json`
4. Applies Alembic migrations
5. Loads the catalogue if it is not already present
6. Confirms exactly 120 restaurants and 3,000 dishes

It does not drop the database, recreate tables, delete users or orders, or overwrite a mismatched catalogue. A second successful run keeps the same catalogue rows, users, and orders.

## Start

```powershell
python scripts\start_server.py
```

`python scripts/start_server.py` is the production launch command. It binds `0.0.0.0` and reads `PORT`, defaulting to `8000`. It always starts exactly one worker and refuses `WEB_CONCURRENCY` or `UVICORN_WORKERS` values other than `1`. Multiple Uvicorn workers are unsupported because Genie conversation and idempotency locks remain in-process. Do not start production with `uvicorn --workers` greater than 1. In production it enables proxy headers and trusts `X-Forwarded-Proto` and `X-Forwarded-For` only from `FORWARDED_ALLOW_IPS`. Production accepts explicit proxy IP addresses or CIDRs only, and rejects `*`. `X-Forwarded-Host` is ignored. Trusted-host checks use the request `Host` header and the hostname from `PUBLIC_ORIGIN`.

## Health checks

- Liveness: `GET /health` returns `{"status":"ok"}`
- Readiness: `GET /health/ready` returns `{"status":"ready"}` when PostgreSQL accepts a query, otherwise HTTP 503 with `{"status":"unavailable"}`

Readiness responses do not include the database URL or credentials.

## Host settings

Configure the host with:

- Build command that installs Python dependencies and builds the frontend
- Release command `python scripts/release.py`
- Start command `python scripts/start_server.py`
- Health check path `/health/ready`
- One instance and one worker

## Render

Do not create the Render service until hosting is approved. When it is approved, use:

- Build command: install Python dependencies, build the frontend, and download `1797832421911-twiggy_genie_v1.zip` into the application directory
- Release command: `python scripts/release.py`
- Start command: `python scripts/start_server.py`
- Health check path: `/health/ready`
- Instance count: 1
- Worker count: 1

Do not set the Render start command to `uvicorn` with more than one worker.

Set `PUBLIC_ORIGIN` to the public HTTPS origin, for example `https://<app-name>.onrender.com`. Leave `MCP_ISSUER_URL` and `MCP_RESOURCE_SERVER_URL` empty so they resolve to that origin and `https://<public-host>/mcp`. Leave `MCP_ALLOWED_HOSTS` empty to allow that hostname, or set the public hostname explicitly. Set `FORWARDED_ALLOW_IPS` to the reverse proxy IP address or CIDR that connects to the app. The default `127.0.0.1` trusts forwarded headers only when that proxy connects from localhost. Production rejects `*`.

## Backups

Use the managed PostgreSQL provider's backup and restore feature. Before a restore:

1. Stop the web process
2. Restore the database backup
3. Run `python scripts/release.py` to confirm migrations and catalogue counts
4. Start the web process and check `/health/ready`

Genie conversations are stored in PostgreSQL, so a database restore also restores chat state that was included in the backup. Take backups before migrations that change stored data.

## Rollback

Redeploy the previous application revision. If a migration must be reversed, restore the matching database backup rather than editing catalogue rows by hand. Do not run a destructive schema reset on a database that contains user orders.

## Not included

This repository does not create cloud services, DNS records, or paid plans. Voice Genie is not part of the deployment.
