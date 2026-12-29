"""BananaVibe's screenshot: the web app with a finished job, from a throwaway service.

SRC is a checkout (nothing to build). In a temporary directory, the real service runs five jobs on a small
sample shop. The scripted agent of BananaVibe's own tests plays both agents, so there is no model, no login
and no network; the commits, the checks and the merge are real. The service is stopped before the directory
is removed.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path

PORT = 3923
URL = f"http://127.0.0.1:{PORT}"
CART = '''"""The cart of the shop."""


def total(prices):
    return sum(prices)
'''
DISCOUNT = '''"""The cart of the shop."""


def total(prices, discount=0):
    """The sum of the prices, less a discount between 0 and 1."""
    if not 0 <= discount <= 1:
        raise ValueError("the discount must be between 0 and 1")
    return round(sum(prices) * (1 - discount), 2)
'''
TESTS = '''import unittest

from cart import total


class Cart(unittest.TestCase):
    def test_total(self):
        self.assertEqual(total([10, 5]), 15)
'''
MORE_TESTS = TESTS + '''
    def test_discount(self):
        self.assertEqual(total([10], 0.5), 5)

    def test_discount_out_of_range(self):
        with self.assertRaises(ValueError):
            total([10], 1.5)
'''
PROJECT = {
    "README.md": "# Shop\n",
    ".gitignore": "__pycache__/\n",
    "cart.py": CART,
    "test_cart.py": TESTS,
    "banana.toml": f'[[checks]]\nname = "tests"\nrun = "{sys.executable} -m unittest -q"\n',
}
# What the scripted agent does, by the goal of the job, in the order the jobs are started.
MERGED = "Fix the flaky cart test"
READY = "Add a discount option to the cart total"  # the job in the picture
FINDING = "the discount has no tests"
LIMITED = "Speed up the product search"  # last: a usage limit holds up every job of that agent
APPROVED = {"verdict": "approve", "findings": ""}
SCRIPTS = {
    MERGED: [
        {"write": {"test_cart.py": TESTS + "\n"}, "status": "done", "summary": "The test no longer depends on order."},
        APPROVED,
    ],
    READY: [
        {
            "say": "`total()` is only called in one place, so an optional argument is enough.",
            "write": {"cart.py": DISCOUNT},
            "run": "python3 -m unittest -q",
            "status": "done",
            "summary": "`total()` takes an optional `discount` between 0 and 1.",
        },
        {
            "verdict": "changes",
            "findings": f"1. `cart.py:4`: {FINDING}. `total([10], 0.5)` and the `ValueError` for "
                        "values outside 0 to 1 could break without anyone noticing.",
        },
        {
            "write": {"test_cart.py": MORE_TESTS},
            "run": "python3 -m unittest -q",
            "status": "done",
            "summary": "- `total()` takes an optional `discount` between 0 and 1 and rounds to cents\n"
                       "- A discount outside that range raises a `ValueError`\n"
                       "- Tests for both. Existing calls behave as before",
        },
        APPROVED,
    ],
    "Move carts from SQLite to PostgreSQL": [
        {"memory": {"QUESTION.md": "Should carts that are older than a year be moved too?\n\nDEFAULT: yes\n"}},
    ],
    "Import products from CSV": [{"say": "Reading the format of the export first.", "sleep": 600}],
    LIMITED: [{"limit": 7200}],
}
SETTLED = ("ready", "needs_you", "waiting")
CONFIG = """port = {port}
max_parallel = 5
min_free_disk_mb = 0

[defaults]
agents = ["claude"]
reviewer = "codex"

[agents.claude]
type = "claude"
command = {command}

[agents.codex]
type = "claude"
command = {command}
"""


def _python() -> str:
    """An interpreter for BananaVibe, which needs Python 3.11: this one, or the newest on PATH."""
    if sys.version_info >= (3, 11):
        return sys.executable
    for minor in range(14, 10, -1):
        found = shutil.which(f"python3.{minor}")
        if found:
            return found
    raise RuntimeError("BananaVibe needs Python 3.11 or later")


def _api(token: str, method: str, path: str, body: dict | None = None) -> dict:
    request = urllib.request.Request(f"{URL}/api{path}", method=method,
                                     data=json.dumps(body).encode() if body is not None else None,
                                     headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            return json.loads(response.read() or b"{}")
    except urllib.error.HTTPError as error:
        raise RuntimeError(f"{method} {path}: {error.code} {error.read().decode(errors='replace')}") from None


def _wait(what: str, ready, seconds: float = 60):
    deadline = time.monotonic() + seconds
    while True:
        try:
            if found := ready():
                return found
        except (urllib.error.URLError, ConnectionError):
            pass
        if time.monotonic() > deadline:
            raise RuntimeError(f"BananaVibe: {what} did not happen in {seconds:.0f} s")
        time.sleep(.2)


def _start(token: str, project: Path, goal: str) -> str:
    """Start a job and wait until it is where the picture shows it; returns its id."""
    time.sleep(1.1)  # the jobs are sorted by the second they were created in
    agent = {"agents": ["codex"]} if goal == LIMITED else {}
    job = _api(token, "POST", "/jobs", {"goal": goal, "project": str(project), **agent})["id"]

    def settled() -> bool:
        now = _api(token, "GET", f"/jobs/{job}")
        if now["status"] in SETTLED:
            return True
        # The job that is still at work stays that way: its session only has to have begun
        return "sleep" in SCRIPTS[goal][0] and bool(now["session"])

    _wait(f"“{goal}”", settled)
    return job


def capture(src: Path, page, shoot) -> None:
    python, agent = _python(), src / "tests" / "fake_agent.py"
    with tempfile.TemporaryDirectory(prefix="bananavibe-") as tmp:
        home, project = Path(tmp) / "home", Path(tmp) / "shop"
        home.mkdir()
        project.mkdir()
        for name, content in PROJECT.items():
            (project / name).write_text(content, encoding="utf-8")
        (home / "config.toml").write_text(
            CONFIG.format(port=PORT, command=json.dumps([python, str(agent)])), encoding="utf-8")
        # The agent finds its script by the text of the prompt. A continued conversation is not told the goal
        # again, only the findings. Nothing is spent, so no cost is shown.
        scripts = {goal: [{"cost": 0, **step} for step in steps] for goal, steps in SCRIPTS.items()}
        scripts[FINDING] = scripts[READY]
        (Path(tmp) / "script.json").write_text(json.dumps(scripts), encoding="utf-8")
        env = {**os.environ, "BANANAVIBE_HOME": str(home), "FAKE_DIR": tmp, "PYTHONPATH": str(src),
               "PYTHONDONTWRITEBYTECODE": "1", "GIT_CONFIG_GLOBAL": os.devnull,
               "GIT_AUTHOR_NAME": "Sample", "GIT_AUTHOR_EMAIL": "sample@example.org",
               "GIT_COMMITTER_NAME": "Sample", "GIT_COMMITTER_EMAIL": "sample@example.org"}
        for command in (["init", "-q", "-b", "main"], ["add", "-A"], ["commit", "-q", "-m", "Start the shop"]):
            subprocess.run(["git", *command], check=True, capture_output=True, cwd=project, env=env)
        service = subprocess.Popen([python, "-P", "-m", "bananavibe", "serve"], env=env, cwd=tmp,
                                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            _wait("the start", lambda: _api("", "GET", "/health")["ok"])
            token = (home / "token").read_text(encoding="utf-8").strip()
            jobs = {goal: _start(token, project, goal) for goal in SCRIPTS}
            _api(token, "POST", f"/jobs/{jobs[MERGED]}/merge", {})
            page.goto(f"{URL}/#/jobs/{jobs[READY]}?token={token}")
            page.get_by_role("button", name="Merge into main").wait_for()
            page.get_by_text("asked for changes").first.wait_for()
            shoot("bananavibe.png")
        finally:
            service.terminate()
            try:
                service.wait(timeout=30)
            except subprocess.TimeoutExpired:
                service.kill()
