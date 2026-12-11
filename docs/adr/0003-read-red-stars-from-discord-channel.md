# ADR 0003: Read Red Stars from the Discord channel (supersedes ADR 0001)

**Status:** accepted (2026-12-11)

## Context
ADR 0001 pointed the game's corporation webhook at our own endpoint and relayed
it to Discord. The owner prefers to keep the webhook pointed at Discord, as the
game intends, and gather the data from the channel.

## Decision
A scheduled Lambda (every minute) reads the configured channels over Discord's
REST API with the bot token. It takes the `data.json` attachment from each
**webhook** message and stores the event. No always-on gateway bot is needed, so
cost stays close to $0.

- Forward sync uses an `after` cursor. A one-off **backfill** walks back through
  the channel history (bounded per run), so events from before the hub existed
  get imported too.
- Cursors only advance after a whole page is processed. Storage is idempotent, so
  re-reading a page is harmless.
- Only messages with a `webhook_id` count, so a member uploading a JSON file can't
  inject data. Attachments are fetched only from Discord's CDN hosts, without the
  bot token, and capped at 64 KB.
- Each raw event is archived to S3 (`discord/<channel>/<message>-<type>.json`).

## Consequences
- Latency is up to about a minute (vs instant with the relay). That's fine for stats.
- The bot must be in the server with **View Channel + Read Message History** on
  those channels, and the **Message Content** privileged intent must be enabled.
  Discord withholds attachments from bots without it.
- If the Discord channel or its messages are deleted before we read them, those
  events are lost (the relay didn't have this risk). Deletion within a minute is
  unlikely; the S3 archive protects everything already read.
- The relay remains available (`redStarSource: "webhook-relay"`) but is not
  deployed by default. That removes the public `/hook` endpoint and two secrets
  from the default attack surface.
