---
name: traces:history
description: >
  List recent report URLs uploaded from this machine by the traces plugin.
  Usage: /traces:history
---

# /traces:history

```sh
ROOT="${GROK_PLUGIN_ROOT:-${CLAUDE_PLUGIN_ROOT:-}}"
python3 "$ROOT/scripts/cli.py" history
```
