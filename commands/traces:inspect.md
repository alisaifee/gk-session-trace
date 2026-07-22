---
name: traces:inspect
description: >
  CLI summary of a session export: event-type counts, tools, and compaction
  events (no browser). Usage: /traces:inspect [--session <id|latest>]
---

# /traces:inspect

```sh
ROOT="${GROK_PLUGIN_ROOT:-${CLAUDE_PLUGIN_ROOT:-}}"
python3 "$ROOT/scripts/cli.py" inspect --session "${SESSION:-latest}"
```

Print the summary. For the full interactive timeline, use `/traces`.
