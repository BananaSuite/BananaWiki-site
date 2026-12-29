"""Recapture an app's screenshots from a disposable instance and update the pages that show them.

    python3 screenshots/capture.py --outdated            # apps whose repository moved since their last capture
    python3 screenshots/capture.py bananagit --src DIR   # capture from a built checkout in DIR
    python3 screenshots/capture.py bananagit --src DIR --out /tmp/shots   # try a module, change nothing here
    python3 screenshots/capture.py --publish SHOTS       # take over what --out wrote to SHOTS/NAME, app by app

apps.json lists the apps: their repository, the commit the published screenshots were taken from, and
whether this directory has a capture module for them (NAME.py with a capture(src, page, shoot) function).
Publishing replaces the images that look different, rewrites their ?v= version and width/height on every
page and records the commit. Needs Playwright with Chromium, and Pillow; pyoxipng makes the images smaller.
"""

from __future__ import annotations

import argparse
import hashlib
import importlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
APPS = HERE / "apps.json"
VIEWPORT = {"width": 1280, "height": 800}
# Two captures of the same app differ in the times, commit ids and keys they show: up to 0.2 % of the pixels.
# An image is replaced when more than this changed, compared with the published one, so that it never drifts
# further than this from the app.
VISIBLE = 0.0025
CHANGED = 24  # how far a colour channel (0 to 255) has to move to count; less is the edges of letters


def _apps() -> dict:
    return json.loads(APPS.read_text(encoding="utf-8"))


def _git(*args: str, cwd: Path = ROOT) -> str:
    return subprocess.run(["git", *args], check=True, capture_output=True, text=True, cwd=cwd).stdout.strip()


def outdated() -> list[str]:
    """The apps whose repository's HEAD is not the commit their screenshots were taken from."""
    return [name for name, app in _apps().items()
            if _git("ls-remote", f"https://github.com/{app['repo']}.git", "HEAD").split()[0] != app.get("commit")]


def _compress(path: Path) -> None:
    try:
        import oxipng
    except ImportError:
        from PIL import Image

        Image.open(path).save(path, optimize=True)
    else:
        oxipng.optimize(path, level=6, strip=oxipng.StripChunks.safe())


def _png_size(path: Path) -> tuple[int, int]:
    header = path.read_bytes()[:24]
    return int.from_bytes(header[16:20], "big"), int.from_bytes(header[20:24], "big")


def looks_different(old: Path, new: Path) -> bool:
    """Whether a visitor could tell the images apart, beyond the times and ids that change in every capture."""
    from PIL import Image, ImageChops

    before, after = Image.open(old).convert("RGB"), Image.open(new).convert("RGB")
    if before.size != after.size:
        return True
    channels = ImageChops.difference(before, after).split()
    strongest = ImageChops.lighter(ImageChops.lighter(channels[0], channels[1]), channels[2])
    changed = sum(strongest.histogram()[CHANGED + 1:])
    return changed > VISIBLE * before.width * before.height


def update_pages(names: list[str]) -> None:
    """Point every page at the new files: the ?v= version and the width and height of each image."""
    pages = [path for path in ROOT.rglob("*.html") if ".git" not in path.parts]
    for name in names:
        image = ROOT / "img" / name
        version = hashlib.sha256(image.read_bytes()).hexdigest()[:12]
        width, height = _png_size(image)
        ref = re.escape(f"img/{name}")
        for page in pages:
            html = page.read_text(encoding="utf-8")
            new = re.sub(rf"({ref}\?v=)[0-9a-f]{{12}}", rf"\g<1>{version}", html)
            new = re.sub(rf'(<img src="[^"]*{ref}\?[^"]*"[^>]*?) width="\d+" height="\d+"',
                         rf'\g<1> width="{width}" height="{height}"', new)
            if new != html:
                page.write_text(new, encoding="utf-8")


def _keep_failure(page, name: str) -> None:
    """Save what the browser showed when a capture failed, in the directory CAPTURE_FAILURES names."""
    if folder := os.environ.get("CAPTURE_FAILURES"):
        Path(folder).mkdir(parents=True, exist_ok=True)
        try:
            page.screenshot(path=f"{folder}/{name}.png", full_page=True, timeout=5000)
            Path(folder, f"{name}.html").write_text(page.content(), encoding="utf-8")
        except Exception as error:  # the page may be gone; the capture's own error matters more
            print(f"{name}: no picture of the failure: {error}", file=sys.stderr)


def capture(name: str, src: Path, target: Path) -> list[str]:
    """Write the app's images to TARGET, with the commit they show in commit.txt; returns their names."""
    from playwright.sync_api import sync_playwright

    module = importlib.import_module(name)
    target.mkdir(parents=True, exist_ok=True)
    written: list[str] = []
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        context = browser.new_context(viewport=VIEWPORT, color_scheme="dark", locale="en-GB",
                                      timezone_id="Europe/Rome", device_scale_factor=1)
        page = context.new_page()

        def shoot(file: str, *, full_page: bool = False) -> None:
            """Save the page as FILE: the 1280x800 viewport, or the whole page at that width."""
            # Not "networkidle": apps that keep an event stream open never reach it
            page.wait_for_load_state("load")
            page.evaluate("document.fonts.ready")
            page.wait_for_timeout(750)
            page.screenshot(path=str(target / file), full_page=full_page, animations="disabled")
            written.append(file)

        try:
            module.capture(src.resolve(), page, shoot)
        except Exception:
            _keep_failure(page, name)
            raise
        finally:
            browser.close()
    for file in written:
        _compress(target / file)
    if (src / ".git").exists():
        (target / "commit.txt").write_text(_git("rev-parse", "HEAD", cwd=src) + "\n", encoding="utf-8")
    return written


def take_over(name: str, shots: Path, *, every: bool = False) -> list[str]:
    """Replace the published images of an app that look different in SHOTS, or EVERY one; returns their names.

    The commit is recorded only with a new image, so an app that looks the same leaves the site as it is.
    """
    changed = []
    for shot in sorted(shots.glob("*.png")):
        published = ROOT / "img" / shot.name
        if every or not published.exists() or looks_different(published, shot):
            shutil.copyfile(shot, published)
            changed.append(shot.name)
    if changed:
        update_pages(changed)
        apps = _apps()
        if (shots / "commit.txt").exists():
            apps[name]["commit"] = (shots / "commit.txt").read_text(encoding="utf-8").strip()
        APPS.write_text(json.dumps(apps, indent=2) + "\n", encoding="utf-8")
    return changed


def _site_problem() -> str:
    """What the site's tests complain about, or "" when they pass."""
    tests = subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", "tests/test_site.py"],
                           capture_output=True, text=True, cwd=ROOT)
    if tests.returncode == 0:
        return ""
    print(tests.stdout, file=sys.stderr)
    failed = re.findall(r"^FAILED \S+?::(\w+)", tests.stdout, re.MULTILINE)
    return f"the site's tests fail with the new images: {', '.join(failed) or 'see the log'}"


def publish(shots: Path, expected: list[str], *, every: bool = False) -> dict:
    """Take over the images of each EXPECTED app from SHOTS/NAME and stage them. An app without images, or
    whose images fail the site's tests, is left as it was and does not hold up the others."""
    result: dict = {"published": [], "same": [], "failed": {}}
    for name in expected:
        if not list((shots / name).glob("*.png")):
            result["failed"][name] = "the capture failed"
            continue
        if not take_over(name, shots / name, every=every):
            result["same"].append(name)
            continue
        if problem := _site_problem():
            _git("checkout", "--", ".")
            _git("clean", "-fdq", "--", "img")
            result["failed"][name] = problem
            continue
        _git("add", "-A", "--", "img", "screenshots/apps.json", "*.html")
        result["published"].append(name)
    return result


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("app", nargs="?")
    parser.add_argument("--src", type=Path, help="a built checkout of the app")
    parser.add_argument("--out", type=Path, help="write the images here and leave the site as it is")
    parser.add_argument("--outdated", action="store_true", help="list apps to recapture, as JSON")
    parser.add_argument("--publish", type=Path, metavar="SHOTS", help="take over the images in SHOTS/NAME")
    parser.add_argument("--apps", nargs="*", default=[], help="with --publish: the apps to expect there")
    parser.add_argument("--every", action="store_true", help="replace images that look the same too")
    args = parser.parse_args()
    apps = _apps()
    if args.outdated:
        names = outdated()
        print(json.dumps({"capture": [name for name in names if apps[name]["module"]],
                          "no_module": [name for name in names if not apps[name]["module"]]}))
        return 0
    if args.publish:
        print(json.dumps(publish(args.publish, args.apps, every=args.every)))
        return 0
    if args.app not in apps or not apps[args.app]["module"] or not args.src:
        parser.error("name an app that has a capture module, and --src")
    sys.path.insert(0, str(HERE))
    with tempfile.TemporaryDirectory(prefix="screenshots-") as tmp:
        target = args.out or Path(tmp)
        written = capture(args.app, args.src, target)
        print(f"{args.app}: captured {', '.join(written)}")
        if not args.out:
            changed = take_over(args.app, target, every=args.every)
            print(f"{args.app}: replaced {', '.join(changed) or 'nothing, they look the same'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
