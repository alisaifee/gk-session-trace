#!/usr/bin/env python3
"""Unit tests for current-session resolution (no network)."""
from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import cli  # noqa: E402


class DetectCurrentTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.home = Path(self._tmp.name)
        self.sessions = self.home / "sessions" / "proj"
        self.sessions.mkdir(parents=True)
        self.addCleanup(self._tmp.cleanup)
        self.cwd_patch = mock.patch.object(Path, "cwd", return_value=self.home / "work")
        self.cwd_patch.start()
        self.addCleanup(self.cwd_patch.stop)
        self.env_clear = mock.patch.dict(os.environ, {}, clear=False)
        self.env_clear.start()
        self.addCleanup(self.env_clear.stop)
        for k in ("GROK_SESSION_ID", "SESSION_ID", "GROK_HOME"):
            os.environ.pop(k, None)
        os.environ["GROK_HOME"] = str(self.home)

    def _write_active(self, rows: list[dict]) -> None:
        (self.home / "active_sessions.json").write_text(
            json.dumps(rows), encoding="utf-8"
        )

    def _mk_session(self, sid: str) -> Path:
        d = self.sessions / sid
        d.mkdir(parents=True, exist_ok=True)
        (d / "summary.json").write_text(
            json.dumps({"generated_title": f"title-{sid[:8]}"}), encoding="utf-8"
        )
        (d / "updates.jsonl").write_text("{}\n", encoding="utf-8")
        return d

    def test_env_wins(self) -> None:
        sid = "019aaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"
        self._mk_session(sid)
        os.environ["GROK_SESSION_ID"] = sid
        self._write_active(
            [{"session_id": "other", "pid": 1, "cwd": str(self.home / "work")}]
        )
        self.assertEqual(cli.detect_current_session_id(), sid)
        target = cli.resolve_target("current")
        self.assertEqual(target["id"], sid)
        self.assertEqual(target["kind"], "session")

    def test_cwd_match_among_alive(self) -> None:
        want = "019bbbbb-bbbb-cccc-dddd-eeeeeeeeeeee"
        other = "019ccccc-bbbb-cccc-dddd-eeeeeeeeeeee"
        self._mk_session(want)
        self._mk_session(other)
        work = self.home / "work"
        work.mkdir()
        self._write_active(
            [
                {
                    "session_id": other,
                    "pid": 2**30,  # not an ancestor; still "alive" via mock
                    "cwd": str(self.home / "elsewhere"),
                    "opened_at": "2026-01-01T00:00:00Z",
                },
                {
                    "session_id": want,
                    "pid": 2**30 - 1,
                    "cwd": str(work),
                    "opened_at": "2026-01-02T00:00:00Z",
                },
            ]
        )
        with mock.patch.object(cli, "_pid_alive", return_value=True):
            with mock.patch.object(cli, "_ancestor_pids", return_value=[os.getpid()]):
                self.assertEqual(cli.detect_current_session_id(), want)
                self.assertEqual(cli.resolve_target("current")["id"], want)

    def test_ancestor_pid_match(self) -> None:
        want = "019ddddd-bbbb-cccc-dddd-eeeeeeeeeeee"
        self._mk_session(want)
        # Use this process pid so ancestor walk finds it.
        self._write_active(
            [
                {
                    "session_id": want,
                    "pid": os.getpid(),
                    "cwd": "/does/not/match",
                    "opened_at": "2026-01-01T00:00:00Z",
                }
            ]
        )
        self.assertEqual(cli.detect_current_session_id(), want)

    def test_ambiguous_without_match_returns_none(self) -> None:
        a = "019eeeeee-bbbb-cccc-dddd-eeeeeeeeeeee"
        b = "019ffffff-bbbb-cccc-dddd-eeeeeeeeeeee"
        self._mk_session(a)
        self._mk_session(b)
        # Alive pids that are not us and not ancestors (unlikely high pids).
        self._write_active(
            [
                {
                    "session_id": a,
                    "pid": 2**30,
                    "cwd": "/x/a",
                    "opened_at": "2026-01-02T00:00:00Z",
                },
                {
                    "session_id": b,
                    "pid": 2**30 - 1,
                    "cwd": "/x/b",
                    "opened_at": "2026-01-03T00:00:00Z",
                },
            ]
        )
        with mock.patch.object(cli, "_pid_alive", return_value=True):
            with mock.patch.object(cli, "_ancestor_pids", return_value=[os.getpid()]):
                self.assertIsNone(cli.detect_current_session_id())
        with mock.patch.object(cli, "detect_current_session_id", return_value=None):
            with self.assertRaises(SystemExit) as ctx:
                cli.resolve_target("current")
            self.assertIn("Could not determine the current Grok session", str(ctx.exception))

    def test_latest_prefers_export_not_current_cwd(self) -> None:
        live = "019gggggg-bbbb-cccc-dddd-eeeeeeeeeeee"
        exp = "019hhhhhh-bbbb-cccc-dddd-eeeeeeeeeeee"
        self._mk_session(live)
        exports = self.home / "trace-exports"
        exports.mkdir()
        # minimal empty-ish gzip tarball is awkward; create empty file with right name
        # list_export_tarballs only needs glob *.tar.gz — size/title optional
        tgz = exports / f"{exp}.tar.gz"
        # Write a tiny valid gzip so title_from_tarball doesn't explode hard
        import gzip

        tgz.write_bytes(gzip.compress(b""))
        work = self.home / "work"
        work.mkdir(exist_ok=True)
        self._write_active(
            [
                {
                    "session_id": live,
                    "pid": os.getpid(),
                    "cwd": str(work),
                    "opened_at": "2026-01-02T00:00:00Z",
                }
            ]
        )
        # latest without env → export first
        target = cli.resolve_target("latest")
        self.assertEqual(target["kind"], "export")
        self.assertEqual(target["id"], exp)

    def test_default_parser_is_current(self) -> None:
        args = cli.build_parser().parse_args(["report"])
        self.assertEqual(args.session, "current")


if __name__ == "__main__":
    unittest.main()
