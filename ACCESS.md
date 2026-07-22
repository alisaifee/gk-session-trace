# ACCESS — what this plugin can touch

Read this before `grok plugin install . --trust` / enable.

## Capabilities

| Action | Scope | Network |
|--------|-------|---------|
| Read session exports | `~/.grok/trace-exports/**` | no |
| Read live sessions | `~/.grok/sessions/**` | no |
| Write packaged tarballs | `$GROK_PLUGIN_DATA/packaged/` | no |
| Write share history | `$GROK_PLUGIN_DATA/shares.jsonl` | no |
| Local HTTP viewer | `127.0.0.1` only (`/traces:local`) | loopback |
| **Share upload (default `/traces`)** | package → `POST /api/upload` | **`https://traces.algor.ist`** |

## Default behavior

`/traces` and `cli.py report` **upload** the export to
[traces.algor.ist](https://traces.algor.ist/) so you get a public report URL
(~7 day TTL on Cloudflare R2). Use `/traces:local` or `cli.py open` to stay offline.

## What it does **not** do

- No hooks — nothing runs automatically on tool use or prompts.
- Does not call xAI telemetry; only the explicit traces.algor.ist API when reporting.
- Does not modify Grok sessions.

## Share privacy

Uploaded tarballs are reachable by **anyone with the report URL**. The delete URL
is returned once in the CLI output; treat it as a secret.

## Compaction

Timeline parsing includes `auto_compact_*` and `compaction_checkpoint` from
`updates.jsonl`. Display-only — the plugin does not trigger compaction.
