"""Shared support for the gate's tests and the load demo: a real throwaway gate (a bare git origin, a JSON file of PR records
(the gate's LocalForge), a temporary gate home and events file), and the real outside-load helpers. The gate fixtures touch
no file outside a temporary directory; the load helpers start real CPU burners, as the load tests and the X-020 demo
require. The rounds the tests run are the gate's own run_once, over real git, with no mock of the gate."""
from __future__ import annotations

import json
import os
import shutil
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path
from unittest import mock

from tools import cosmos_gate as gate
from tools import cosmos_gate_load as load
from tools import cosmos_proc as subprocess

OWNER = "owner-user"
ID = ["-c", "user.name=t", "-c", "user.email=t@t.invalid"]
CLAIM = ("Backlog: F-100\nNow possible: a reviewer sees the round judge the head.\n"
         "Proof: python -m unittest runtime.tests.test_cosmos_gate")
TRUST_FILE = "tools/cosmos_gate_extra.py"  # a trust path: a PR that changes it needs the owner's approval


def isolated_gate_env(home, *, events=None, **extra):
    """An env dict isolating BOTH a test's gate home and its event log from the owner's real ~/.cosmos (X-031).

    Gate code calls ``cosmos_events.record()`` (judged / merged / needs_approval / profile_auto_approved / skipped /
    ...). With only ``COSMOS_GATE_HOME`` patched, ``cosmos_events.events_file()`` falls back to
    ``Path.home()/.cosmos/events.jsonl``, so the synthetic rows land in the owner's real log. Every test that patches
    the gate home to drive gate code must therefore point ``COSMOS_EVENTS_FILE`` at a throwaway path too. Returns a
    plain dict, so callers can pass it to ``mock.patch.dict(os.environ, ...)`` or merge it into a subprocess ``env=``.
    """
    home = Path(home)
    env = {"COSMOS_GATE_HOME": str(home), "COSMOS_EVENTS_FILE": str(events or home / "events.jsonl")}
    env.update(extra)
    return env


def run_git(cwd, *args) -> str:
    return subprocess.run(["git", *ID, *args], cwd=str(cwd), capture_output=True, text=True, check=True,
                          stdin=subprocess.DEVNULL).stdout.strip()


# --- X-145/X-146: real outside load, shared by the load tests and the X-020 demo -----------------------------------------

BURN = "import time\nend = time.time() + float(__import__('sys').argv[1])\nwhile time.time() < end:\n    pass\n"


def outside_burners(seconds: float, count: int | None = None) -> list[int]:
    """Burners that are NOT in this process's tree: a short-lived launcher starts them and exits, as another program on the
    owner's machine would be. Returns their pids; they end by themselves after ``seconds``."""
    count = count or min(os.cpu_count() or 2, 8)
    launcher = textwrap.dedent(f'''
        import subprocess, sys
        for _ in range({count}):
            p = subprocess.Popen([sys.executable, "-c", {BURN!r}, "{seconds}"], stdin=subprocess.DEVNULL,
                                 stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            print(p.pid, flush=True)
    ''')
    done = subprocess.run([sys.executable, "-c", launcher], capture_output=True, text=True, timeout=120,
                          stdin=subprocess.DEVNULL)
    return [int(line) for line in done.stdout.split()]


def stop_pids(pids):
    for pid in pids:
        subprocess.kill_tree(pid)


def controlled_outside_load(root: int, pids):
    """Keep real CPU sampling, but restrict it to the experiment's root and burners so unrelated work cannot change the result."""
    real_snapshot = load.snapshot
    allowed = {root, *pids}

    def controlled_snapshot():
        return {pid: row for pid, row in real_snapshot().items() if pid in allowed}

    return mock.patch.object(load, "snapshot", controlled_snapshot)


class QuietForge(gate.LocalForge):
    """The local forge, without the two steps that publish on a real forge after a verdict (the lessons PR and the bookkeeping
    PR): these tests judge heads, they do not record lessons."""

    def push_lesson(self, statement, about, evidence):
        return "not recorded in this test"

    def open_bookkeeping(self, item_ids, number, sha):
        return "not opened in this test"


_LOCAL_ORIGIN_TEMPLATE: Path | None = None
_FAST_IMPORT_SEQ = 0


def _local_origin_template() -> Path:
    global _LOCAL_ORIGIN_TEMPLATE
    if _LOCAL_ORIGIN_TEMPLATE is not None and _LOCAL_ORIGIN_TEMPLATE.is_dir():
        return _LOCAL_ORIGIN_TEMPLATE
    import atexit
    tpl_root = Path(tempfile.mkdtemp(prefix="cosmos-gate-local-tpl-"))
    atexit.register(shutil.rmtree, tpl_root, True)
    seed = tpl_root / "seed"
    origin = tpl_root / "origin.git"
    run_git(tpl_root, "init", "-q", "-b", "main", str(seed))
    (seed / "src").mkdir()
    (seed / "src" / "a.txt").write_text("one\ntwo\nthree\n", encoding="utf-8")
    (seed / "README.md").write_text("readme\n", encoding="utf-8")
    run_git(seed, "add", ".")
    run_git(seed, "commit", "-q", "-m", "seed")
    run_git(tpl_root, "clone", "-q", "--bare", str(seed), str(origin))
    _LOCAL_ORIGIN_TEMPLATE = origin
    return origin


class LocalGate(unittest.TestCase):
    """A temporary origin with main, PR records, a gate home and an events file. Subclass or compose; call ``setUp``."""

    def setUp(self):
        self.temp = Path(tempfile.mkdtemp(prefix="cosmos-gate-local-"))
        self.addCleanup(shutil.rmtree, self.temp, True)
        self.origin = self.temp / "origin.git"
        self.records = self.temp / "forge.json"
        self.gate_home = self.temp / "gate-home"
        shutil.copytree(_local_origin_template(), self.origin)
        self.records.write_text(json.dumps({"owner": OWNER, "prs": [], "statuses": {}, "comments": [], "merged": []}),
                                encoding="utf-8")
        env = mock.patch.dict(os.environ, isolated_gate_env(self.gate_home, events=self.temp / "events.jsonl"))
        env.start()
        self.addCleanup(env.stop)
        os.environ.pop("COSMOS_GATE_RUNTIME", None)
        self.forge = QuietForge(self.origin, self.records)
        self.marker = self.temp / "check-ran.txt"
        # one required check that leaves a marker file when it runs: a refusal before any check leaves no marker
        marker = str(self.marker).replace("\\", "/")
        self.profile = {"required": [
            {"name": "test:probe", "class": "test", "always": True,
             "argv": [sys.executable, "-c", f"open({marker!r}, 'a').write('ran')"]}],
            "advisory": [], "holdout": None, "real_projects": [], "budget_seconds": 600}
        gate.approve_profile(self.forge.repo(), gate.profile_hash(self.profile), "test", content=self.profile)

    def clone(self, name: str) -> Path:
        work = self.temp / name
        run_git(self.temp, "clone", "-q", str(self.origin), str(work))
        return work

    @staticmethod
    def _origin_ref(origin: Path, refname: str) -> str | None:
        loose = origin.joinpath(*refname.split("/"))
        try:
            val = loose.read_text(encoding="utf-8").strip()
            if len(val) == 40:
                return val
        except OSError:
            pass
        packed = origin / "packed-refs"
        try:
            for line in packed.read_text(encoding="utf-8").splitlines():
                if not line or line.startswith("#") or line.startswith("^"):
                    continue
                sha, _, ref = line.partition(" ")
                if ref == refname and len(sha) == 40:
                    return sha
        except OSError:
            pass
        return None

    def commit_to(self, branch: str, files: dict[str, str], base: str = "main", fresh: bool = False) -> str:
        """Commit ``files`` on ``branch`` in origin; returns the new head SHA. The branch continues from its own head, or from
        ``base`` when it does not exist yet (or ``fresh``: a rewrite, pushed with force, the way a rebase is)."""
        global _FAST_IMPORT_SEQ
        import time as _time
        base_sha = None if fresh else self._origin_ref(self.origin, f"refs/heads/{branch}")
        if not fresh and not base_sha:
            probe = subprocess.run(["git", "--git-dir", str(self.origin), "rev-parse", "--verify", "-q",
                                    f"refs/heads/{branch}"], capture_output=True, text=True)
            if probe.returncode == 0 and probe.stdout.strip():
                base_sha = probe.stdout.strip()
        if not base_sha:
            base_sha = self._origin_ref(self.origin, f"refs/heads/{base}")
            if not base_sha:
                base_sha = subprocess.run(["git", "--git-dir", str(self.origin), "rev-parse", "--verify",
                                           f"refs/heads/{base}"], capture_output=True, text=True, check=True).stdout.strip()
        _FAST_IMPORT_SEQ += 1
        ts = int(_time.time()) + _FAST_IMPORT_SEQ
        msg = f"change {', '.join(files)}\n".encode("utf-8")
        parts: list[bytes] = [
            f"commit refs/heads/{branch}\n".encode("utf-8"),
            f"author t <t@t.invalid> {ts} +0000\n".encode("utf-8"),
            f"committer t <t@t.invalid> {ts} +0000\n".encode("utf-8"),
            f"data {len(msg)}\n".encode("utf-8"),
            msg,
            f"from {base_sha}\n".encode("utf-8"),
        ]
        for path, text in files.items():
            norm = path.replace("\\", "/")
            if " " in norm or '"' in norm or norm.startswith('"'):
                norm = '"' + norm.replace('"', '\\"') + '"'
            blob = text.encode("utf-8")
            parts.append(f"M 100644 inline {norm}\n".encode("utf-8"))
            parts.append(f"data {len(blob)}\n".encode("utf-8"))
            parts.append(blob)
            parts.append(b"\n")
        cmd = ["git", "--git-dir", str(self.origin), "fast-import", "--quiet"]
        if fresh:
            cmd.append("--force")
        subprocess.run(cmd, input=b"".join(parts), capture_output=True, check=True)
        resolved = self._origin_ref(self.origin, f"refs/heads/{branch}")
        if resolved:
            return resolved
        return subprocess.run(["git", "--git-dir", str(self.origin), "rev-parse", f"refs/heads/{branch}"],
                              capture_output=True, text=True, check=True).stdout.strip()

    def open_pr(self, number: int, branch: str, files: dict[str, str], body: str = CLAIM, labels=None, author: str = OWNER) -> str:
        sha = self.commit_to(branch, files)
        data = json.loads(self.records.read_text(encoding="utf-8"))
        data["prs"].append({"number": number, "title": f"PR {number}", "head_ref": branch, "head_repo": "local/origin",
                            "base_repo": "local/origin", "author": author, "labels": ["cosmos-gate"] if labels is None else labels,
                            "body": body, "state": "open"})
        self.records.write_text(json.dumps(data), encoding="utf-8")
        return sha

    def round(self, **kwargs):
        """One gate round over the open PRs: the gate's own run_once. Returns the results by PR number."""
        results = gate.run_once(self.forge, self.profile, 600, **kwargs)
        return {r["pr"]: r for r in results}

    def state(self) -> dict:
        path = self.gate_home / "state.json"
        return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}
