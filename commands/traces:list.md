---
name: traces:list
description: >
  List Grok session exports and recent live sessions available to upload.
  Usage: /traces:list
---

# /traces:list

```sh
ROOT="${GROK_PLUGIN_ROOT:-${CLAUDE_PLUGIN_ROOT:-}}"
python3 "$ROOT/scripts/cli.py" list
```

Tell the user: `/traces --session <id>` uploads and returns the report link.
