# Runbook

All commands run in AWS CloudShell (us-west-2) unless stated otherwise. Stack
outputs: `aws cloudformation describe-stacks --stack-name HadesStarHub --query "Stacks[0].Outputs"`.

## Alerts

| Alarm | Meaning | First steps |
|---|---|---|
| `ChannelPollErrors` | Reading the Discord channel failed 5+ times in 15 minutes | `ChannelPoll` logs. A 401 means the bot token is wrong or was reset. A 403 means the bot lost access to the channel. Attachments missing means the Message Content intent was turned off. Nothing is skipped: the cursor only moves after a page is stored, so it catches up once fixed. |
| `IngestErrors` / `IngestFailuresAlarm` (relay mode only) | Webhook events failed to store, archive or forward | CloudWatch Logs → `Ingest` log group, search `failed`. Data is in S3 whenever archive succeeded; fix, then replay (below). |
| `WhiteStarPollErrors` | Bucket listing or fetches failing for 2+ runs | Check the `WhiteStarPoll` logs. The bucket name may have changed (`whitestarBucket` in `infra/cdk.json`). The watermark only advances past handled objects, and an incomplete bucket listing raises instead of advancing. Objects that return 403/404/410 are skipped and logged by name (`whitestar_object_skipped`). Matches stay in the source bucket for about a month, so fix within that window and nothing is lost. |
| `WhiteStarLiveErrors` | Live feed fetch or parse failing 3+ times an hour | `WhiteStarLive` logs. The URL may have moved, or the format changed: a parse failure on the whole file raises; single bad matches are dropped and counted as `rejected`. In-progress data recovers on the next good poll. |
| `ApiErrors` / `Api5xx` | Website API failing | `Api` logs; DynamoDB throttling or a bad deploy. Roll back by reverting the PR. |
| `InteractionsErrors` | Slash commands failing | `Interactions` logs. A 401 storm means the public key in `cdk.json` is wrong. |
| Budget | Spend above 80% of the monthly budget | Cost Explorer → by service. Most likely abuse of the API: lower throttling, or add WAF. |

## Rotate secrets

- **Discord bot token:** Developer Portal → Bot → Reset Token → paste into the
  `DiscordBotToken…` secret. Picked up within 5 minutes (Lambda secret cache).
- **Discord channel webhook:** delete it in Discord and create a new one, then
  update the `DiscordForwardWebhook…` secret.
- **Game webhook path secret:** `aws secretsmanager rotate-secret` isn't wired
  up. Instead: Secrets Manager → `IngestPathSecret…` → Retrieve → Edit → paste a
  new 40-character random value (`python3 -c "import secrets;print(secrets.token_urlsafe(30))"`),
  then run `scripts/show-webhook-url.sh` and update the game setting. Events sent
  to the old URL get a 404 until then.

## Re-read a channel from scratch

Delete the channel's cursor items (DynamoDB → table → items `STATE#discord_after#<channel>`,
`STATE#discord_backfill_before#<channel>`, `STATE#discord_backfill_done#<channel>`).
The next runs re-read the whole channel. Storage is idempotent, so nothing is
double counted.

## Replay archived events

Raw webhook events (and every White Star object) are archived in the
`RawArchive` bucket. Storage is idempotent, so replays never double count:

```bash
git clone <repo> && cd <repo>
python3 scripts/replay_raw.py <RawArchive bucket> <table name> webhook/2026/12/
```

## Restore the database

Point-in-time recovery is on (35 days): DynamoDB → table → Backups → **Restore
to point in time** creates a new table. Then point the stack at it, or copy items
back. The table has deletion protection on and is retained if the stack is
deleted.

## Costs (expected)

Mostly free tier at corp scale: Lambda, DynamoDB on-demand, API Gateway HTTP API,
CloudFront, S3, Secrets Manager ($0.40 per secret per month, so $1.20) and
CloudWatch logs. Expect about $1–3 a month.
