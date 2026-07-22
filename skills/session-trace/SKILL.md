---
name: session-trace
description: >
  Automate Grok session export → upload to traces.algor.ist → report URL.
  Also local timeline viewing and compaction inspection.
---

# session-trace

## Default: cloud report link

```sh
ROOT="${GROK_PLUGIN_ROOT:-${CLAUDE_PLUGIN_ROOT:-}}"
python3 "$ROOT/scripts/cli.py" report --session latest
# or current session / explicit id:
python3 "$ROOT/scripts/cli.py" report --session current --open
```

Returns:

- **Report URL** — `https://traces.algor.ist/s/<slug>` (full interactive UI)
- **Delete URL** — private, one-time capability
- **Expires** — default ~7 days (R2)

Packaging order:

1. Existing `~/.grok/trace-exports/<id>.tar.gz`
2. Official `grok trace --local -o … <id>` when available
3. Fallback tarball of `~/.grok/sessions/**/<id>/`

Upload API: `POST https://traces.algor.ist/api/upload`  
Site source: https://github.com/indynull/traces

## Local only

```sh
python3 "$ROOT/scripts/cli.py" open --session latest
```

## Inspect / history

```sh
python3 "$ROOT/scripts/cli.py" inspect --session latest
python3 "$ROOT/scripts/cli.py" history
python3 "$ROOT/scripts/cli.py" list
```

## Compaction

Timeline includes `auto_compact_started`, `auto_compact_completed`,
`compaction_checkpoint` from `updates.jsonl` (including `_x.ai/session/update`).

## Privacy

Report links are **public**. Only upload when the user wants a shareable report
(default `/traces` does upload). Use `/traces:local` for offline.
