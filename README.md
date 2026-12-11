# Hades' Star Hub

Red Star and White Star stats for Hades' Star corporations: a public website, a
read-only JSON API and Discord slash commands, running serverless on AWS for a few
dollars a month or less.

- **Red Stars** come from the in-game corporation webhook, which keeps posting to
  your Discord channel as usual. Every minute a job reads new messages in that
  channel over Discord's API and stores each event's `data.json`. On first run it
  also backfills the channel's history. No always-on bot is needed.
- **White Stars** come from the game's public match-report bucket, polled every
  30 minutes and archived permanently (the source only keeps about a month).
- **Live White Stars** (matches in progress, scheduled end, corp level/XP/badge)
  come from the game's live match feed, polled every 10 minutes once its URL is
  set (`whitestarLiveUrl` in `infra/cdk.json`). Its scores are always 0, so
  results still come from the final reports.
- **Discord bot** commands (`/player`, `/corp`, `/site`) are served over HTTP by a
  Lambda, so there's no always-on server.

```mermaid
flowchart LR
  game[Game webhook] --> chan[Discord channel]
  cron[EventBridge 1 min] --> reader[channel-poll λ]
  chan -->|REST API, bot token| reader
  reader --> raw[(S3 raw archive)]
  reader --> ddb[(DynamoDB)]
  sched[EventBridge 30 min] --> poll[whitestar λ]
  gcs[Public White Star bucket] --> poll
  poll --> raw
  poll --> ddb
  user[Browser] --> cf[CloudFront]
  cf --> s3[(S3 site)]
  cf -->|/api/*, cached 60s| api[api λ] --> ddb
  discord[Discord] -->|signed interactions| inter[interactions λ] --> ddb
```

## Getting started

First-time setup (AWS account, GitHub, Discord) is in **[docs/setup.md](docs/setup.md)**.
Day-to-day operations (secrets rotation, replays, restores, costs) are in
**[docs/runbook.md](docs/runbook.md)**.

## Development

```bash
python3.13 -m venv .venv && . .venv/bin/activate
pip install -r requirements-dev.txt
pytest                         # unit + contract tests (DynamoDB via moto)
ruff check . && ruff format --check . && mypy
python scripts/dev_server.py   # http://localhost:8000 with sample data, no AWS needed
```

Every change goes through a pull request. CI runs lint, strict typing, Bandit,
pip-audit, gitleaks, CodeQL, the test suite against both storage backends, and a
CDK synth that fails on any unsuppressed cdk-nag finding. Merging to `main`
deploys through GitHub OIDC; there are no AWS keys anywhere.

## Layout

| Path | What |
|---|---|
| `src/hshub/models.py` | Strict validation of untrusted game payloads |
| `src/hshub/store.py`, `dynamo.py` | Storage contract, in-memory and DynamoDB implementations |
| `src/hshub/discord_channel.py` | Reads Red Star events out of the Discord channel (cursors, backfill, rate limits) |
| `src/hshub/handlers/` | Lambda entry points (channel_poll, api, interactions, whitestar_poll, register_commands; ingest for the optional relay) |
| `web/` | Static site (no build step, no third-party code) |
| `infra/` | AWS CDK app (Python) |
| `scripts/` | Bootstrap, Lambda build, webhook URL, replay, local dev server |
| `docs/` | Setup, runbook, architecture decisions |
