"""Checks for screenshots/capture.py: which images it takes over, and what it does when an app fails.

They work on a copy of the site in a temporary directory, with images made here; no app is started.
"""

from __future__ import annotations

import importlib.util
import json
import shutil
import subprocess
from pathlib import Path

import pytest

Image = pytest.importorskip("PIL.Image", reason="Pillow compares the images")
ROOT = Path(__file__).resolve().parents[1]
WIKI = "kanban.png"


@pytest.fixture
def site(tmp_path, monkeypatch):
    """The capture script, working on a copy of the site under git."""
    copy = tmp_path / "site"
    shutil.copytree(ROOT, copy, ignore=shutil.ignore_patterns(".git", "__pycache__"))
    for command in (["init", "-q"], ["add", "-A"],
                    ["-c", "user.name=t", "-c", "user.email=t@t", "-c", "commit.gpgsign=false", "commit", "-qm", "t"]):
        subprocess.run(["git", *command], check=True, cwd=copy)
    spec = importlib.util.spec_from_file_location("capture_check", copy / "screenshots" / "capture.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    monkeypatch.setenv("BANANAWIKI_SRC", str(tmp_path / "none"))
    monkeypatch.setenv("BANANACHAT_SRC", str(tmp_path / "none"))
    return module


def shots(site, app: str, name: str, box: tuple[int, int, int, int] | None) -> Path:
    """What a capture of APP would leave: the published image, with BOX painted over."""
    folder = site.ROOT.parent / "shots" / app
    folder.mkdir(parents=True, exist_ok=True)
    image = Image.open(site.ROOT / "img" / name).convert("RGB")
    if box:
        image.paste((200, 60, 60), box)
    image.save(folder / name)
    (folder / "commit.txt").write_text("a" * 40 + "\n", encoding="utf-8")
    return folder.parent


def commit_of(site, app: str) -> str:
    return json.loads(site.APPS.read_text(encoding="utf-8"))[app]["commit"]


def test_an_image_with_only_another_time_stays(site):
    before = (site.ROOT / "img" / WIKI).read_bytes(), commit_of(site, "bananawiki")
    folder = shots(site, "bananawiki", WIKI, (600, 300, 660, 315))
    assert site.publish(folder, ["bananawiki"]) == {"published": [], "same": ["bananawiki"], "failed": {}}
    assert ((site.ROOT / "img" / WIKI).read_bytes(), commit_of(site, "bananawiki")) == before
    assert site.publish(folder, ["bananawiki"], every=True)["published"] == ["bananawiki"]


def test_a_visible_change_is_published_with_its_version_and_commit(site):
    result = site.publish(shots(site, "bananawiki", WIKI, (600, 300, 700, 400)), ["bananawiki"])
    assert result == {"published": ["bananawiki"], "same": [], "failed": {}}
    version = site.hashlib.sha256((site.ROOT / "img" / WIKI).read_bytes()).hexdigest()[:12]
    assert f"img/{WIKI}?v={version}" in (site.ROOT / "index.html").read_text(encoding="utf-8")
    assert commit_of(site, "bananawiki") == "a" * 40


def test_one_app_that_fails_does_not_hold_up_the_others(site):
    """BananaWiki's image lost the banana in its top bar, and BananaGit has no images at all."""
    published = (site.ROOT / "img" / WIKI).read_bytes()
    shots(site, "bananawiki", WIKI, (0, 0, 1280, 800))
    folder = shots(site, "bananachat", "bananachat.png", (600, 300, 700, 400))
    result = site.publish(folder, ["bananagit", "bananawiki", "bananachat"])
    assert result["published"] == ["bananachat"] and sorted(result["failed"]) == ["bananagit", "bananawiki"]
    assert "banana" in result["failed"]["bananawiki"], "the message names the test"
    assert (site.ROOT / "img" / WIKI).read_bytes() == published
    staged = site._git("diff", "--cached", "--name-only").splitlines()
    assert "img/bananachat.png" in staged and f"img/{WIKI}" not in staged
    assert site._git("diff", "--name-only") == ""


def test_every_app_with_a_module_has_one():
    apps = json.loads((ROOT / "screenshots" / "apps.json").read_text(encoding="utf-8"))
    for name, app in apps.items():
        assert (ROOT / "screenshots" / f"{name}.py").is_file() == app["module"], name
