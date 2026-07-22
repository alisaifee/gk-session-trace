---
name: traces:local
description: >
  Open a session export in the local timeline SPA (no upload). Same UI as
  traces.algor.ist on loopback only.
  Usage: /traces:local [--session <id|latest|current>] [--port N]
---

# /traces:local

```sh
ROOT="${GROK_PLUGIN_ROOT:-${CLAUDE_PLUGIN_ROOT:-}}"
python3 "$ROOT/scripts/cli.py" open \
  --session "${SESSION:-current}" \
  ${PORT:+--port "$PORT"}
```

Print the `http://127.0.0.1:…/local` URL. Server stays up until interrupted.
