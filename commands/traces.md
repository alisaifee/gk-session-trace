---
name: traces
description: >
  Package a Grok session export, upload it to https://traces.algor.ist, and
  return the public report URL for the full interactive timeline (tools,
  messages, compaction). Usage:
  /traces [--session <id|latest|current>] [--local] [--open] [--title "..."]
---

# /traces — upload report → get share link

**Default automation:** package **this** session → upload to
[traces.algor.ist](https://traces.algor.ist/) (R2, ~7 days) → print the **full
report URL**.

Source app: https://github.com/indynull/traces

## Resolve plugin paths

```sh
ROOT="${GROK_PLUGIN_ROOT:-${CLAUDE_PLUGIN_ROOT:-}}"
```

If `ROOT` is empty, find the installed `traces` plugin dir (`scripts/cli.py`).

## Parse args

| Flag | Default | Meaning |
|------|---------|---------|
| `--session <id\|latest\|current>` | **`current`** | This Grok chat (env / active_sessions), or an explicit id / export |
| `--local` | off | **Do not upload** — open loopback SPA only |
| `--open` | off | Open the report (or local) URL in the browser |
| `--title "..."` | from summary | Title stored with the share |
| `--ttl-days N` | server default (~7) | 1–30 days |

**Session aliases**

- **`current`** (default) — resolve this conversation via `GROK_SESSION_ID` /
  `SESSION_ID`, else `~/.grok/active_sessions.json` (parent PID chain, then cwd
  match). Does **not** fall back to an unrelated export.
- **`latest`** — newest `~/.grok/trace-exports/*.tar.gz`, else newest live
  session. Use when you intentionally want the newest packaged export.

If `current` cannot be resolved, fail with a clear error and ask for
`--session <id>` or `--session latest`. Do not invent a different session.

## Run (default = cloud report)

```sh
python3 "$ROOT/scripts/cli.py" report \
  --session "${SESSION:-current}" \
  ${TITLE:+--title "$TITLE"} \
  ${TTL:+--ttl-days "$TTL"} \
  ${OPEN:+--open}
```

**Local only** (if user passed `--local`):

```sh
python3 "$ROOT/scripts/cli.py" open \
  --session "${SESSION:-current}" \
  ${OPEN:+} ${NO_BROWSER:---no-browser}
```

(When `--local` without `--open`, still open the browser unless they asked not to.)

## What to tell the user

Always surface these fields from the CLI output prominently:

1. **Report URL** — `https://traces.algor.ist/s/...` (the full interactive timeline)
2. **Expires** — ~7 days on R2
3. **Delete URL** — private; only way to remove early

Confirm the resolved **Session** / **Title** matches what the user intended.

Remind once: the link is **public**; the export may contain prompts, paths, and tool I/O.

## Constraints

- Default path **uploads**. Use `--local` when they want offline-only.
- Default session is **current**, not the newest export on disk.
- Do not invent events. Compaction rows come from `updates.jsonl`.
- Prefer pasting the report URL as a clickable markdown link.
