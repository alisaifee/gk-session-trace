# gk-session-trace

**Grok Build plugin** that packages a session export, uploads it to
[traces.algor.ist](https://traces.algor.ist/), and returns a **public report URL**
for the full interactive timeline.

From inside the Grok TUI:

```text
/traces  →  package session  →  POST /api/upload  →  https://traces.algor.ist/s/…
```

- Site: [https://traces.algor.ist/](https://traces.algor.ist/)
- Viewer source: [indynull/traces](https://github.com/indynull/traces)
- This plugin: [nooscraft/gk-session-trace](https://github.com/nooscraft/gk-session-trace)

---

## Why

Grok session exports (`.tar.gz` under `~/.grok/trace-exports/`, or live session
dirs under `~/.grok/sessions/`) are hard to browse in the terminal. This plugin
automates the same path as the website:

1. Resolve the session (or package a live one)
2. Upload the tarball to traces.algor.ist (Cloudflare R2, ~7 day TTL)
3. Print the **report URL** so you can open the full timeline in a browser

The timeline includes tool calls, messages, thoughts, subagents, and
**compaction** events (`auto_compact_started` / `auto_compact_completed` /
`compaction_checkpoint`).

---

## Install (Grok Build TUI)

```bash
git clone git@github.com:nooscraft/gk-session-trace.git
cd gk-session-trace

grok plugin install . --trust
grok plugin enable traces
```

Then **start a new Grok session**. Confirm with `/plugins` that `traces` is enabled.

Read [ACCESS.md](./ACCESS.md) before `--trust` (default `/traces` **uploads**).

---

## Session selection

| Alias | Meaning |
|-------|---------|
| **`current`** (default) | This Grok conversation: `GROK_SESSION_ID` / `SESSION_ID`, else `~/.grok/active_sessions.json` (match parent PID, then cwd). Never falls back to an unrelated export. |
| **`latest`** | Newest `~/.grok/trace-exports/*.tar.gz`, else newest live session. |
| **`<id>` / path** | Explicit export id, live session id, or filesystem path. |

Bare `/traces` in the TUI should share **this chat**. If resolution fails, the CLI exits with instructions instead of uploading a different export.

## Use inside the TUI

| Command | What it does |
|---------|----------------|
| **`/traces`** | Package + **upload** → print report URL |
| `/traces --session latest` | Newest export on disk (not necessarily this chat) |
| `/traces --session <id>` | Specific export or session id |
| `/traces --open` | Also open the report in a browser |
| `/traces --title "…"` | Set share title |
| `/traces:share` | Same as `/traces` |
| `/traces:local` | Local SPA only (no upload) |
| `/traces:list` | List exports and live sessions |
| `/traces:inspect` | Event counts + compaction (terminal) |
| `/traces:history` | Recent report URLs from this machine |

### Example TUI flow

```
You:  /traces
Grok: TRACE REPORT READY
      Session: 019f8af5-…
      Report:  https://traces.algor.ist/s/019f8af5…-……
      Expires: … (~7 days on R2)
      Delete:  https://traces.algor.ist/d/… (private)
```

Open that report URL for the full interactive UI (same as uploading on the website).

---

## CLI (without the TUI)

```bash
# Default automation: package *this* session → upload → report URL
python3 scripts/cli.py report
python3 scripts/cli.py report --session current --open
python3 scripts/cli.py report --session latest          # newest export on disk
python3 scripts/cli.py report --session 019f5f97-05a3-7d10-95f8-4f499adc013f

# Local timeline only (127.0.0.1, no upload)
python3 scripts/cli.py open

# Discovery / history
python3 scripts/cli.py list
python3 scripts/cli.py history
python3 scripts/cli.py inspect

# Package only (no upload)
python3 scripts/cli.py export --session <live-session-id>
```

### Packaging order

1. Existing `~/.grok/trace-exports/<id>.tar.gz`
2. Official `grok trace --local -o … <id>` when available
3. Fallback tarball of `~/.grok/sessions/**/<id>/`

### Upload API

`POST https://traces.algor.ist/api/upload` (multipart `file`, plus `sessionId` /
`sessionPrefix` / `title`). Response includes `url`, `deleteUrl`, `expiresAt`
(~7 days). See [indynull/traces](https://github.com/indynull/traces) worker.

---

## What the report contains

| Source file | Timeline content |
|-------------|------------------|
| `updates.jsonl` | User / agent / thought chunks, tools, plan, subagents, **compaction** |
| `events.jsonl` | Turn start/end markers, errors |
| `summary.json` | Title, model, duration |

Compaction rows appear as **compact ▶ / checkpoint / compact ■** when present.

Optional local SPA (same UI family as the site) lives under `viewer/` for
`/traces:local`.

---

## Privacy

| Mode | Network |
|------|---------|
| **`/traces` (default)** | Uploads the **full** export to traces.algor.ist. Link is **public**. |
| `/traces:local` | Loopback only; nothing leaves the machine. |

Exports can include prompts, tool I/O, file paths, and secrets. Only use
`/traces` when you intend to share that content.

Share history is stored locally at `$GROK_PLUGIN_DATA/shares.jsonl`
(fallback `~/.grok/traces-plugin/shares.jsonl`).

---

## Environment

| Variable | Default | Meaning |
|----------|---------|---------|
| `GROK_HOME` | `~/.grok` | Session / export root |
| `GROK_PLUGIN_ROOT` | set by Grok | Plugin install path |
| `GROK_PLUGIN_DATA` | set by Grok | Writable plugin data |
| `TRACES_SHARE_API` | `https://traces.algor.ist/api/upload` | Upload endpoint |
| `TRACES_SHARE_ORIGIN` | `https://traces.algor.ist` | Report link origin |
| `TRACES_PORT` | `8765` | Local viewer port |

---

## Layout

```
gk-session-trace/
  plugin.json              # Grok plugin manifest
  README.md                # this file
  ACCESS.md                # trust / privacy surface
  commands/                # slash commands (/traces, …)
  scripts/cli.py           # report | open | list | inspect | history
  skills/session-trace/    # agent skill
  viewer/                  # optional local SPA (vendored from traces.algor.ist)
```

---

## Development

```bash
python3 scripts/cli.py list
python3 scripts/cli.py report                 # current session
python3 -m unittest tests/test_resolve_current.py -v
grok plugin validate .
```

No hooks — nothing records in the background. Enable the plugin only for slash
commands and skills.

---

## License

Apache-2.0. Timeline UI assets under `viewer/` are adapted from
[indynull/traces](https://github.com/indynull/traces) for local auto-load.
See [NOTICE](./NOTICE).
