---
name: traces:share
description: >
  Alias for the default /traces report flow: package + upload to
  traces.algor.ist and print the public report URL.
  Usage: /traces:share [--session <id|latest>] [--title "..."] [--open]
---

# /traces:share

Same as `/traces` (upload + report URL). Kept as an explicit name.

```sh
ROOT="${GROK_PLUGIN_ROOT:-${CLAUDE_PLUGIN_ROOT:-}}"
python3 "$ROOT/scripts/cli.py" report \
  --session "${SESSION:-latest}" \
  ${TITLE:+--title "$TITLE"} \
  ${OPEN:+--open}
```

Print **Report URL**, **Expires**, and **Delete URL**.
