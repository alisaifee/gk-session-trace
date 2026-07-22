#!/usr/bin/env python3
"""traces — automate Grok session exports → https://traces.algor.ist report links.

Default flow (report):
  1. Resolve session / export (or package a live session)
  2. Upload the .tar.gz to traces.algor.ist (Cloudflare R2, ~7 day TTL)
  3. Print the public report URL (+ private delete URL)

Also supports local-only viewing (same SPA as the site) and CLI inspect.
Source site: https://github.com/indynull/traces
"""
from __future__ import annotations

import argparse
import json
import os
import socket
import subprocess
import sys
import tarfile
import time
import urllib.error
import urllib.request
import webbrowser
from datetime import datetime, timezone
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Optional
from urllib.parse import urlparse

SHARE_API = os.environ.get("TRACES_SHARE_API", "https://traces.algor.ist/api/upload")
SHARE_ORIGIN = os.environ.get("TRACES_SHARE_ORIGIN", "https://traces.algor.ist").rstrip("/")
DEFAULT_PORT = int(os.environ.get("TRACES_PORT", "8765"))
SKIP_NAMES = {".DS_Store", ".git"}
SKIP_SUFFIXES = {".lock"}


def grok_home() -> Path:
    return Path(os.environ.get("GROK_HOME") or Path.home() / ".grok").expanduser()


def plugin_root() -> Path:
    env = os.environ.get("GROK_PLUGIN_ROOT") or os.environ.get("CLAUDE_PLUGIN_ROOT")
    if env:
        return Path(env).expanduser().resolve()
    return Path(__file__).resolve().parent.parent


def plugin_data() -> Path:
    env = os.environ.get("GROK_PLUGIN_DATA") or os.environ.get("CLAUDE_PLUGIN_DATA")
    if env:
        p = Path(env).expanduser().resolve()
    else:
        p = Path.home() / ".grok" / "traces-plugin"
    p.mkdir(parents=True, exist_ok=True)
    return p


def shares_log() -> Path:
    return plugin_data() / "shares.jsonl"


def trace_exports_dir() -> Path:
    return grok_home() / "trace-exports"


def sessions_root() -> Path:
    return grok_home() / "sessions"


def viewer_dir() -> Path:
    return plugin_root() / "viewer"


def _mtime(p: Path) -> float:
    try:
        return p.stat().st_mtime
    except OSError:
        return 0.0


def _read_summary_title(summary: dict[str, Any]) -> str:
    title = (
        summary.get("generated_title")
        or summary.get("session_summary")
        or summary.get("title")
        or ""
    )
    return title.strip()[:80] if isinstance(title, str) else ""


def title_from_tarball(path: Path) -> str:
    try:
        with tarfile.open(path, "r:gz") as tf:
            for m in tf.getmembers():
                if m.name.endswith("summary.json") and m.isfile():
                    f = tf.extractfile(m)
                    if not f:
                        continue
                    return _read_summary_title(
                        json.loads(f.read().decode("utf-8", "replace"))
                    )
    except Exception:
        pass
    return ""


# ---------------------------------------------------------------------------
# Discovery
# ---------------------------------------------------------------------------


def list_export_tarballs() -> list[dict[str, Any]]:
    root = trace_exports_dir()
    out: list[dict[str, Any]] = []
    if not root.is_dir():
        return out
    for p in root.glob("*.tar.gz"):
        sid = p.name[: -len(".tar.gz")]
        out.append(
            {
                "kind": "export",
                "id": sid,
                "path": str(p),
                "title": title_from_tarball(p),
                "mtime": _mtime(p),
                "size": p.stat().st_size,
            }
        )
    out.sort(key=lambda r: r["mtime"], reverse=True)
    return out


def list_live_sessions(limit: int = 40) -> list[dict[str, Any]]:
    root = sessions_root()
    out: list[dict[str, Any]] = []
    if not root.is_dir():
        return out
    for summary in root.rglob("summary.json"):
        session_dir = summary.parent
        if not (session_dir / "updates.jsonl").exists() and not (
            session_dir / "chat_history.jsonl"
        ).exists():
            continue
        sid = session_dir.name
        title = ""
        try:
            data = json.loads(summary.read_text(encoding="utf-8", errors="replace"))
            title = _read_summary_title(data)
        except Exception:
            pass
        updates = session_dir / "updates.jsonl"
        mtime = max(_mtime(summary), _mtime(updates) if updates.exists() else 0)
        out.append(
            {
                "kind": "session",
                "id": sid,
                "path": str(session_dir),
                "title": title,
                "mtime": mtime,
                "size": 0,
            }
        )
    out.sort(key=lambda r: r["mtime"], reverse=True)
    return out[:limit]


def active_sessions_path() -> Path:
    return grok_home() / "active_sessions.json"


def read_active_sessions() -> list[dict[str, Any]]:
    path = active_sessions_path()
    if not path.is_file():
        return []
    try:
        data = json.loads(path.read_text(encoding="utf-8", errors="replace"))
    except (OSError, json.JSONDecodeError):
        return []
    if not isinstance(data, list):
        return []
    return [e for e in data if isinstance(e, dict) and e.get("session_id")]


def _pid_alive(pid: int) -> bool:
    if not isinstance(pid, int) or pid <= 0:
        return False
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        # Process exists but we cannot signal it.
        return True
    except OSError:
        return False


def _ancestor_pids(max_depth: int = 48) -> list[int]:
    """Walk the parent PID chain starting at this process (Linux /proc)."""
    pids: list[int] = []
    pid = os.getpid()
    for _ in range(max_depth):
        if pid in pids:
            break
        pids.append(pid)
        try:
            with open(f"/proc/{pid}/status", encoding="utf-8") as f:
                ppid = None
                for line in f:
                    if line.startswith("PPid:"):
                        ppid = int(line.split()[1])
                        break
        except (OSError, ValueError):
            break
        if ppid is None or ppid <= 1 or ppid == pid:
            break
        pid = ppid
    return pids


def _env_session_id() -> Optional[str]:
    for key in ("GROK_SESSION_ID", "SESSION_ID"):
        raw = os.environ.get(key)
        if raw and raw.strip():
            return raw.strip()
    return None


def detect_current_session_id() -> Optional[str]:
    """Best-effort id for the Grok session that owns this process / cwd.

    Agent tool shells often lack GROK_SESSION_ID (hooks get it; bash tools may
    not). Fall back to ~/.grok/active_sessions.json:
      1) entry whose pid is in our parent chain
      2) alive entry whose cwd exactly matches process cwd
      3) alive entry with the longest cwd path-prefix match
      4) the only alive active entry
    Ambiguous multi-session cases without a cwd/pid match return None rather
    than guessing a stale export.
    """
    env_id = _env_session_id()
    if env_id:
        return env_id

    entries = read_active_sessions()
    if not entries:
        return None

    ancestors = set(_ancestor_pids())
    for e in entries:
        try:
            pid = int(e.get("pid"))
        except (TypeError, ValueError):
            continue
        if pid in ancestors:
            return str(e["session_id"])

    alive: list[dict[str, Any]] = []
    for e in entries:
        try:
            pid = int(e["pid"]) if e.get("pid") is not None else None
        except (TypeError, ValueError):
            pid = None
        if pid is not None and not _pid_alive(pid):
            continue
        alive.append(e)

    if not alive:
        return None

    try:
        cwd = Path.cwd().resolve()
    except OSError:
        cwd = None

    if cwd is not None:
        exact: list[dict[str, Any]] = []
        for e in alive:
            raw = e.get("cwd")
            if not raw:
                continue
            try:
                if Path(str(raw)).expanduser().resolve() == cwd:
                    exact.append(e)
            except OSError:
                continue
        if exact:
            exact.sort(key=lambda e: str(e.get("opened_at") or ""), reverse=True)
            return str(exact[0]["session_id"])

        best: Optional[dict[str, Any]] = None
        best_len = -1
        for e in alive:
            raw = e.get("cwd")
            if not raw:
                continue
            try:
                scwd = Path(str(raw)).expanduser().resolve()
                cwd.relative_to(scwd)
            except (OSError, ValueError):
                continue
            n = len(str(scwd))
            if n > best_len:
                best_len = n
                best = e
        if best:
            return str(best["session_id"])

    if len(alive) == 1:
        return str(alive[0]["session_id"])

    return None


def resolve_by_id(key: str, kind: Optional[str] = None) -> dict[str, Any]:
    """Resolve a concrete session/export id (not latest/current aliases)."""
    if kind in (None, "export"):
        for row in list_export_tarballs():
            if row["id"] == key or row["id"].startswith(key) or key in row["id"]:
                return row
        exp = trace_exports_dir() / f"{key}.tar.gz"
        if exp.is_file():
            return {
                "kind": "export",
                "id": key,
                "path": str(exp),
                "title": title_from_tarball(exp),
                "mtime": _mtime(exp),
                "size": exp.stat().st_size,
            }

    if kind in (None, "session"):
        for row in list_live_sessions(limit=200):
            if row["id"] == key or row["id"].startswith(key) or key in row["id"]:
                return row
        for summary in sessions_root().rglob("summary.json"):
            if summary.parent.name == key or summary.parent.name.startswith(key):
                d = summary.parent
                return {
                    "kind": "session",
                    "id": d.name,
                    "path": str(d),
                    "title": "",
                    "mtime": _mtime(d),
                    "size": 0,
                }

    raise SystemExit(f"Could not resolve session/export: {key!r}")


def resolve_target(session: str) -> dict[str, Any]:
    """Resolve --session to export tarball or live session dir.

    Defaults use ``current`` (this Grok chat). ``latest`` is export-first for
    when you explicitly want the newest packaged tarball.
    """
    session = (session or "current").strip()

    if session in ("current", "this"):
        sid = detect_current_session_id()
        if not sid:
            raise SystemExit(
                "Could not determine the current Grok session "
                "(no GROK_SESSION_ID and no matching ~/.grok/active_sessions.json entry).\n"
                "Pass --session <id>, or --session latest for the newest export."
            )
        try:
            return resolve_by_id(sid)
        except SystemExit:
            raise SystemExit(
                f"Detected current session id {sid!r} but found no live session "
                f"dir or export for it under {sessions_root()} / {trace_exports_dir()}.\n"
                "Pass --session <id> or --session latest."
            ) from None

    if session in ("latest", "last"):
        # Optional convenience: if env points at a live session, prefer it.
        env_id = _env_session_id()
        if env_id:
            try:
                return resolve_by_id(env_id)
            except SystemExit:
                pass
        exports = list_export_tarballs()
        if exports:
            return exports[0]
        lives = list_live_sessions(limit=1)
        if lives:
            return lives[0]
        raise SystemExit(
            "No session exports or live sessions found under "
            f"{trace_exports_dir()} / {sessions_root()}"
        )

    p = Path(session).expanduser()
    if p.is_file() and (
        p.name.endswith(".tar.gz") or p.suffix in {".tgz", ".gz", ".tar"}
    ):
        return {
            "kind": "export",
            "id": p.stem.replace(".tar", ""),
            "path": str(p.resolve()),
            "title": title_from_tarball(p) or p.name,
            "mtime": _mtime(p),
            "size": p.stat().st_size,
        }
    if p.is_dir() and (
        (p / "updates.jsonl").exists()
        or (p / "summary.json").exists()
        or (p / "chat_history.jsonl").exists()
    ):
        title = ""
        s = p / "summary.json"
        if s.is_file():
            try:
                title = _read_summary_title(
                    json.loads(s.read_text(encoding="utf-8", errors="replace"))
                )
            except Exception:
                pass
        return {
            "kind": "session",
            "id": p.name,
            "path": str(p.resolve()),
            "title": title or p.name,
            "mtime": _mtime(p),
            "size": 0,
        }

    kind = None
    key = session
    if session.startswith("export:"):
        kind, key = "export", session.split(":", 1)[1]
    elif session.startswith("session:"):
        kind, key = "session", session.split(":", 1)[1]

    return resolve_by_id(key, kind=kind)


# ---------------------------------------------------------------------------
# Package
# ---------------------------------------------------------------------------


def _should_skip(path: Path) -> bool:
    return path.name in SKIP_NAMES or path.suffix in SKIP_SUFFIXES


def package_session_dir(session_dir: Path, dest: Path) -> Path:
    session_dir = session_dir.resolve()
    sid = session_dir.name
    dest.parent.mkdir(parents=True, exist_ok=True)
    with tarfile.open(dest, "w:gz") as tf:
        for f in sorted(session_dir.rglob("*")):
            if not f.is_file() or _should_skip(f):
                continue
            try:
                if f.stat().st_size > 80 * 1024 * 1024:
                    continue
            except OSError:
                continue
            arcname = f"{sid}/{f.relative_to(session_dir).as_posix()}"
            tf.add(f, arcname=arcname)
    return dest


def try_grok_trace_local(session_id: str, dest: Path) -> Optional[Path]:
    """Use official `grok trace --local` when available."""
    grok = shutil_which("grok")
    if not grok:
        return None
    dest.parent.mkdir(parents=True, exist_ok=True)
    try:
        proc = subprocess.run(
            [grok, "trace", "--local", "-o", str(dest), session_id],
            capture_output=True,
            text=True,
            timeout=180,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    if proc.returncode != 0:
        return None
    if dest.is_file() and dest.stat().st_size > 0:
        return dest
    # default location
    default = trace_exports_dir() / f"{session_id}.tar.gz"
    if default.is_file():
        return default
    return None


def shutil_which(cmd: str) -> Optional[str]:
    from shutil import which

    return which(cmd)


def ensure_tarball(target: dict[str, Any], *, prefer_official: bool = True) -> Path:
    if target["kind"] == "export":
        return Path(target["path"])

    session_dir = Path(target["path"])
    sid = target["id"]
    out = plugin_data() / "packaged" / f"{sid}.tar.gz"

    # Fresh enough cache?
    updates = session_dir / "updates.jsonl"
    summary = session_dir / "summary.json"
    if (
        out.is_file()
        and _mtime(out) >= _mtime(updates)
        and _mtime(out) >= _mtime(summary)
    ):
        return out

    out.parent.mkdir(parents=True, exist_ok=True)
    if prefer_official:
        official = try_grok_trace_local(sid, out)
        if official:
            print(f"Packaged via `grok trace --local` → {official}", file=sys.stderr)
            return official

    print(f"Packaging live session {sid} → {out}", file=sys.stderr)
    return package_session_dir(session_dir, out)


# ---------------------------------------------------------------------------
# Compaction scan
# ---------------------------------------------------------------------------


def scan_compaction(tar_path: Path) -> list[dict[str, Any]]:
    events: list[dict[str, Any]] = []
    try:
        with tarfile.open(tar_path, "r:gz") as tf:
            for m in tf.getmembers():
                if not m.name.endswith("updates.jsonl"):
                    continue
                f = tf.extractfile(m)
                if not f:
                    continue
                for line in f.read().decode("utf-8", "replace").splitlines():
                    if "auto_compact" not in line and "compaction_checkpoint" not in line:
                        continue
                    try:
                        raw = json.loads(line)
                    except json.JSONDecodeError:
                        continue
                    update = (raw.get("params") or {}).get("update") or raw.get("update") or {}
                    et = update.get("sessionUpdate") or update.get("session_update")
                    if et in (
                        "auto_compact_started",
                        "auto_compact_completed",
                        "compaction_checkpoint",
                    ):
                        events.append(
                            {
                                "type": et,
                                "ts": raw.get("timestamp") or raw.get("ts"),
                                "update": {
                                    k: update[k]
                                    for k in update
                                    if k
                                    not in (
                                        "sessionUpdate",
                                        "session_update",
                                        "summary_preview",
                                    )
                                },
                            }
                        )
    except Exception as e:
        events.append({"type": "error", "error": str(e)})
    return events


# ---------------------------------------------------------------------------
# Local HTTP server
# ---------------------------------------------------------------------------


class ViewerHandler(SimpleHTTPRequestHandler):
    bundle_path: Path
    root_dir: Path

    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=str(self.root_dir), **kwargs)

    def log_message(self, fmt: str, *args: Any) -> None:
        sys.stderr.write("%s - %s\n" % (self.address_string(), fmt % args))

    def do_GET(self) -> None:  # noqa: N802
        parsed = urlparse(self.path)
        path = parsed.path
        if path in ("/local/trace.tar.gz", "/local/trace.tar.gz/"):
            self._send_file(self.bundle_path, "application/gzip")
            return
        if path in ("/local", "/local/"):
            self._send_file(self.root_dir / "index.html", "text/html; charset=utf-8")
            return
        if path == "/":
            self.send_response(302)
            self.send_header("Location", "/local")
            self.end_headers()
            return
        return super().do_GET()

    def _send_file(self, path: Path, content_type: str) -> None:
        if not path.is_file():
            self.send_error(404, f"Missing {path.name}")
            return
        data = path.read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)


def free_port(preferred: int) -> int:
    for port in [preferred] + list(range(preferred + 1, preferred + 20)):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            try:
                s.bind(("127.0.0.1", port))
                return port
            except OSError:
                continue
    raise SystemExit("No free port for local viewer")


def serve_viewer(bundle: Path, port: int, open_browser: bool) -> int:
    root = viewer_dir()
    if not (root / "index.html").is_file():
        raise SystemExit(f"Viewer not found at {root}/index.html")
    if not bundle.is_file():
        raise SystemExit(f"Bundle not found: {bundle}")

    ViewerHandler.bundle_path = bundle.resolve()
    ViewerHandler.root_dir = root.resolve()

    port = free_port(port)
    httpd = ThreadingHTTPServer(("127.0.0.1", port), ViewerHandler)
    url = f"http://127.0.0.1:{port}/local"
    print(f"Local timeline: {url}")
    print(f"Bundle:         {bundle}")
    print("Press Ctrl+C to stop the server.")

    if open_browser:
        try:
            webbrowser.open(url)
        except Exception:
            pass

    comps = scan_compaction(bundle)
    if comps:
        print(f"\nCompaction events: {len(comps)}")
        for c in comps[:8]:
            u = c.get("update") or {}
            bits = "  ".join(f"{k}={v}" for k, v in list(u.items())[:5])
            print(f"  • {c.get('type')}: {bits}")

    try:
        httpd.serve_forever(poll_interval=0.5)
    except KeyboardInterrupt:
        print("\nStopped.")
    finally:
        httpd.server_close()
    return 0


# ---------------------------------------------------------------------------
# Upload to traces.algor.ist
# ---------------------------------------------------------------------------


def upload_share(
    bundle: Path,
    title: str = "",
    session_id: str = "",
    ttl_days: Optional[int] = None,
) -> dict[str, Any]:
    """POST multipart to /api/upload (see indynull/traces worker)."""
    boundary = f"----traces{os.urandom(8).hex()}"
    filename = bundle.name
    file_bytes = bundle.read_bytes()
    if not session_id:
        session_id = bundle.name.replace(".tar.gz", "")
    if not title:
        title = session_id
    # slug uses first 12 chars of session prefix (worker sanitize)
    session_prefix = session_id.replace("-", "")[:12] if session_id else "sess"

    def part(
        name: str,
        value: bytes,
        filename: Optional[str] = None,
        ctype: Optional[str] = None,
    ) -> bytes:
        disp = f'Content-Disposition: form-data; name="{name}"'
        if filename:
            disp += f'; filename="{filename}"'
        headers = [disp.encode()]
        if ctype:
            headers.append(f"Content-Type: {ctype}".encode())
        return b"\r\n".join([f"--{boundary}".encode(), *headers, b"", value, b""])

    parts = [
        part("file", file_bytes, filename=filename, ctype="application/gzip"),
        part("sessionPrefix", session_prefix.encode()),
        part("sessionId", session_id.encode()),
        part("title", title.encode()),
    ]
    if ttl_days is not None:
        parts.append(part("ttlDays", str(int(ttl_days)).encode()))
    body = b"".join(parts + [f"--{boundary}--\r\n".encode()])

    req = urllib.request.Request(
        SHARE_API,
        data=body,
        method="POST",
        headers={
            "Content-Type": f"multipart/form-data; boundary={boundary}",
            "Content-Length": str(len(body)),
            "User-Agent": "gk-session-trace/1.1 (grok-plugin)",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=180) as resp:
            raw = resp.read().decode("utf-8", "replace")
            data = json.loads(raw)
            data["_status"] = resp.status
            return data
    except urllib.error.HTTPError as e:
        err_body = e.read().decode("utf-8", "replace")
        try:
            data = json.loads(err_body)
        except Exception:
            data = {"error": err_body or str(e)}
        code = data.get("code") or ""
        msg = data.get("error") or err_body or str(e)
        raise SystemExit(f"Upload failed ({e.code}{': ' + code if code else ''}): {msg}") from e
    except urllib.error.URLError as e:
        raise SystemExit(f"Upload failed (network): {e}") from e


def persist_share(record: dict[str, Any]) -> None:
    path = shares_log()
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as f:
        f.write(json.dumps(record, ensure_ascii=False) + "\n")


def print_report_card(
    *,
    target: dict[str, Any],
    bundle: Path,
    data: dict[str, Any],
    comps: list[dict[str, Any]],
) -> str:
    """Human + agent-friendly report card. Returns the public URL."""
    url = data.get("url") or f"{SHARE_ORIGIN}/s/{data.get('slug')}"
    delete_url = data.get("deleteUrl") or data.get("delete_url") or ""
    expires = data.get("expiresAt") or data.get("expires_at") or ""
    slug = data.get("slug") or ""
    ttl = data.get("ttlDays") or data.get("ttl_days") or 7
    size = data.get("sizeBytes") or bundle.stat().st_size
    title = target.get("title") or title_from_tarball(bundle) or target["id"]

    lines = [
        "",
        "════════════════════════════════════════════════════════",
        "  TRACE REPORT READY",
        "════════════════════════════════════════════════════════",
        f"  Title:     {title}",
        f"  Session:   {target['id']}",
        f"  Source:    {target['kind']}  ({bundle.name}, {size:,} bytes)",
        f"  Report:    {url}",
    ]
    if expires:
        lines.append(f"  Expires:   {expires}  (~{ttl} days on R2)")
    if delete_url:
        lines.append(f"  Delete:    {delete_url}")
        lines.append("             (private — only way to remove early)")
    if comps:
        lines.append(f"  Compaction:{len(comps)} event(s) on the timeline")
    lines.append("════════════════════════════════════════════════════════")
    lines.append("")
    lines.append(f"Open the full interactive report: {url}")
    lines.append("")
    print("\n".join(lines))
    return url


# ---------------------------------------------------------------------------
# Commands
# ---------------------------------------------------------------------------


def cmd_list(args: argparse.Namespace) -> int:
    exports = list_export_tarballs()
    sessions = list_live_sessions(limit=args.limit)
    print("## Exports  (~/.grok/trace-exports/*.tar.gz)\n")
    if not exports:
        print("  (none)")
    for r in exports[: args.limit]:
        ts = datetime.fromtimestamp(r["mtime"], tz=timezone.utc).strftime(
            "%Y-%m-%d %H:%M UTC"
        )
        title = r["title"] or "—"
        size_kb = r["size"] / 1024
        print(f"  {r['id'][:36]:36}  {ts}  {size_kb:8.1f} KB  {title}")
    print("\n## Live sessions  (~/.grok/sessions/**)\n")
    if not sessions:
        print("  (none)")
    for r in sessions:
        ts = datetime.fromtimestamp(r["mtime"], tz=timezone.utc).strftime(
            "%Y-%m-%d %H:%M UTC"
        )
        title = r["title"] or "—"
        print(f"  {r['id'][:36]:36}  {ts}  {title}")
    print(
        "\nReport (upload + link):  python3 scripts/cli.py report [--session current|latest|<id>]\n"
        "Local only:              python3 scripts/cli.py open [--session current|latest|<id>]"
    )
    return 0


def cmd_export(args: argparse.Namespace) -> int:
    target = resolve_target(args.session)
    if target["kind"] == "export" and not args.force_repackage:
        print(target["path"])
        return 0
    if target["kind"] == "export":
        print(target["path"])
        return 0
    dest = (
        Path(args.out)
        if args.out
        else plugin_data() / "packaged" / f"{target['id']}.tar.gz"
    )
    official = try_grok_trace_local(target["id"], dest)
    if official:
        print(official)
        return 0
    package_session_dir(Path(target["path"]), dest)
    print(dest)
    return 0


def cmd_open(args: argparse.Namespace) -> int:
    target = resolve_target(args.session)
    bundle = ensure_tarball(target)
    print(f"Resolved {target['kind']} {target['id']}")
    if target.get("title"):
        print(f"Title: {target['title']}")
    return serve_viewer(bundle, port=args.port, open_browser=not args.no_browser)


def cmd_report(args: argparse.Namespace) -> int:
    """Automated: package → upload to traces.algor.ist → print report URL."""
    target = resolve_target(args.session)
    print(f"Resolved {target['kind']} {target['id']}", file=sys.stderr)
    if target.get("title"):
        print(f"Title: {target['title']}", file=sys.stderr)

    bundle = ensure_tarball(target)
    size = bundle.stat().st_size
    print(
        f"Uploading {bundle.name} ({size:,} bytes) → {SHARE_ORIGIN} …",
        file=sys.stderr,
    )

    data = upload_share(
        bundle,
        title=args.title or target.get("title") or target["id"],
        session_id=target["id"],
        ttl_days=args.ttl_days,
    )
    comps = scan_compaction(bundle)
    url = print_report_card(target=target, bundle=bundle, data=data, comps=comps)

    record = {
        "ts": datetime.now(timezone.utc).isoformat(),
        "session_id": target["id"],
        "title": target.get("title") or "",
        "slug": data.get("slug"),
        "url": url,
        "deleteUrl": data.get("deleteUrl") or data.get("delete_url") or "",
        "expiresAt": data.get("expiresAt") or "",
        "sizeBytes": data.get("sizeBytes") or size,
        "bundle": str(bundle),
        "compaction_count": len(comps),
    }
    try:
        persist_share(record)
    except OSError:
        pass

    if args.json:
        print(json.dumps(record, indent=2))

    if args.open:
        try:
            webbrowser.open(url)
        except Exception:
            pass
    return 0


# back-compat alias
cmd_share = cmd_report


def cmd_history(args: argparse.Namespace) -> int:
    path = shares_log()
    if not path.is_file():
        print("No shares yet. Run: python3 scripts/cli.py report  # current session")
        return 0
    rows = []
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        if not line.strip():
            continue
        try:
            rows.append(json.loads(line))
        except json.JSONDecodeError:
            continue
    rows = rows[-args.limit :]
    for r in reversed(rows):
        print(f"{r.get('ts', '?'):28}  {r.get('url', '')}")
        if r.get("title"):
            print(f"  {r['title']}")
        if r.get("expiresAt"):
            print(f"  expires {r['expiresAt']}")
    return 0


def cmd_inspect(args: argparse.Namespace) -> int:
    from collections import Counter

    target = resolve_target(args.session)
    bundle = ensure_tarball(target)
    print(f"## {target['kind']} {target['id']}")
    if target.get("title"):
        print(f"Title: {target['title']}")
    print(f"Bundle: {bundle}  ({bundle.stat().st_size:,} bytes)")

    counts: Counter[str] = Counter()
    tool_counts: Counter[str] = Counter()
    try:
        with tarfile.open(bundle, "r:gz") as tf:
            for m in tf.getmembers():
                if not m.name.endswith("updates.jsonl"):
                    continue
                f = tf.extractfile(m)
                if not f:
                    continue
                for line in f.read().decode("utf-8", "replace").splitlines():
                    if not line.strip():
                        continue
                    if "tool_call_update" in line and not any(
                        x in line for x in ("completed", "failed", "isError")
                    ):
                        continue
                    try:
                        raw = json.loads(line)
                    except json.JSONDecodeError:
                        continue
                    update = (raw.get("params") or {}).get("update") or {}
                    et = update.get("sessionUpdate") or ""
                    if not et:
                        continue
                    if et in (
                        "user_message_chunk",
                        "agent_message_chunk",
                        "agent_thought_chunk",
                    ):
                        counts[et] += 1
                    elif et == "tool_call":
                        counts["tool_call"] += 1
                        tool_counts[str(update.get("title") or "unknown")] += 1
                    elif et == "tool_call_update":
                        counts["tool_result"] += 1
                    else:
                        counts[et] += 1
    except Exception as e:
        print(f"Parse error: {e}")
        return 1

    print("\n### Event types (from updates.jsonl)")
    for k, v in counts.most_common():
        mark = (
            "  ← compaction"
            if "compact" in k or k == "compaction_checkpoint"
            else ""
        )
        print(f"  {v:5d}  {k}{mark}")
    if tool_counts:
        print("\n### Tools")
        for k, v in tool_counts.most_common(20):
            print(f"  {v:5d}  {k}")

    comps = scan_compaction(bundle)
    print(f"\n### Compaction ({len(comps)} events)")
    if not comps:
        print("  (none)")
    for c in comps:
        u = c.get("update") or {}
        bits = "  ".join(f"{k}={v}" for k, v in list(u.items())[:8])
        print(f"  • {c.get('type')}: {bits}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="traces",
        description=(
            "Upload Grok session exports to traces.algor.ist and print the report URL "
            "(or open a local timeline)."
        ),
    )
    sub = p.add_subparsers(dest="cmd", required=True)

    # Primary automated path
    pr = sub.add_parser(
        "report",
        help="Package + upload to traces.algor.ist → print full report URL (default flow)",
    )
    pr.add_argument(
        "--session",
        default="current",
        help="current (default) | latest | id | path | export:… | session:…",
    )
    pr.add_argument("--title", default="", help="Title stored with the share")
    pr.add_argument(
        "--ttl-days",
        type=int,
        default=None,
        help="TTL days 1–30 (server default ~7)",
    )
    pr.add_argument(
        "--open",
        action="store_true",
        help="Open the report URL in your browser",
    )
    pr.add_argument(
        "--json",
        action="store_true",
        help="Also emit a JSON record of the share",
    )
    pr.set_defaults(func=cmd_report)

    # Alias
    ps = sub.add_parser("share", help="Alias for report")
    ps.add_argument("--session", default="current")
    ps.add_argument("--title", default="")
    ps.add_argument("--ttl-days", type=int, default=None)
    ps.add_argument("--open", action="store_true")
    ps.add_argument("--json", action="store_true")
    ps.set_defaults(func=cmd_report)

    pl = sub.add_parser("list", help="List exports and live sessions")
    pl.add_argument("--limit", type=int, default=20)
    pl.set_defaults(func=cmd_list)

    po = sub.add_parser("open", help="Open the timeline viewer locally (no upload)")
    po.add_argument("--session", default="current")
    po.add_argument("--port", type=int, default=DEFAULT_PORT)
    po.add_argument("--no-browser", action="store_true")
    po.set_defaults(func=cmd_open)

    pe = sub.add_parser("export", help="Package a live session as .tar.gz only")
    pe.add_argument("--session", default="current")
    pe.add_argument("--out", default="")
    pe.add_argument("--force-repackage", action="store_true")
    pe.set_defaults(func=cmd_export)

    pi = sub.add_parser("inspect", help="CLI summary of events + compaction")
    pi.add_argument("--session", default="current")
    pi.set_defaults(func=cmd_inspect)

    ph = sub.add_parser("history", help="Recent share URLs from this machine")
    ph.add_argument("--limit", type=int, default=20)
    ph.set_defaults(func=cmd_history)

    return p


def main(argv: Optional[list[str]] = None) -> int:
    args = build_parser().parse_args(argv)
    return int(args.func(args) or 0)


if __name__ == "__main__":
    sys.exit(main())
