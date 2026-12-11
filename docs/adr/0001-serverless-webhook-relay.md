# ADR 0001: Serverless webhook relay instead of an always-on bot

**Status:** superseded by [ADR 0003](0003-read-red-stars-from-discord-channel.md) (2026-12-11). Still available as `redStarSource: "webhook-relay"`.

## Context
The game's corporation webhook only knows how to post Discord-webhook requests
(multipart: embed JSON, `data.json`, image). We need the data, and the corp's
Discord channel must keep receiving the messages.

## Options
1. **Relay:** point the game at our HTTPS endpoint; store `data.json`, forward the
   original request to the real Discord webhook. Slash commands use Discord's HTTP
   interactions endpoint.
2. **Channel reader:** keep the webhook on Discord; run a gateway bot (always-on
   compute) that reads the channel.

## Decision
Option 1. It costs close to nothing, has no servers to patch, captures events even
if Discord is down, and keeps a raw archive for replays.

## Consequences
- If the game refuses non-Discord URLs, we fall back to option 2. The storage and
  website don't change; only the ingestion adapter does.
- The ingest endpoint must forward byte-for-byte and pass Discord's status and
  rate-limit headers back to the game.
- Storage failures must never block forwarding. They're logged and alarmed, and
  the S3 archive allows replay.
