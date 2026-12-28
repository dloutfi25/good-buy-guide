"""One-command publish: build, validate, sync site/ to the public repo and push.

Usage: python site/publish.py [--dry-run] [--allow-placeholders] [-m MESSAGE] [--no-verify]

Steps: (1) build into a temp dir; by default refuse to continue if any REPLACE placeholder remains in
site.json; (2) clone/update the public repo into site/.publish-cache; (3) mirror site/ source into its site/ folder
(GitHub Actions there builds and deploys Pages); (4) commit with a neutral identity and push; (5) poll the live site.
Standard library only; needs git with push access to the public repo.
"""
import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

HERE = Path(__file__).parent
sys.path.insert(0, str(HERE))
import build  # noqa: E402

DEFAULT_REPO = "https://github.com/dloutfi25/good-buy-guide.git"
CACHE = HERE / ".publish-cache"
IDENTITY = {"GIT_AUTHOR_NAME": "Good Buy Guide Editorial Team", "GIT_COMMITTER_NAME": "Good Buy Guide Editorial Team",
            "GIT_AUTHOR_EMAIL": "noreply@users.noreply.github.com",
            "GIT_COMMITTER_EMAIL": "noreply@users.noreply.github.com"}
SKIP = shutil.ignore_patterns("dist", "__pycache__", ".publish-cache", "*.pyc")


def git(*args, cwd=CACHE, check=True):
    env = {**os.environ, **IDENTITY}
    r = subprocess.run(["git", *args], cwd=cwd, env=env, text=True, capture_output=True)
    if check and r.returncode:
        raise SystemExit(f"git {' '.join(args)} failed:\n{r.stderr or r.stdout}")
    return r.stdout.strip()


def verify_live(base_url: str, expected_urls: int, timeout: int = 240) -> bool:
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            with urllib.request.urlopen(base_url + "/sitemap.xml?cb=" + str(int(time.time())), timeout=15) as r:
                if r.status == 200 and r.read().decode().count("<loc>") == expected_urls:
                    return True
        except Exception:
            pass
        time.sleep(10)
    return False


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--repo", default=DEFAULT_REPO)
    ap.add_argument("-m", "--message", default="Update site content")
    ap.add_argument("--dry-run", action="store_true", help="build and sync locally but do not commit or push")
    ap.add_argument("--allow-placeholders", action="store_true",
                    help="publish even if REPLACE placeholders remain (not for production)")
    ap.add_argument("--no-verify", action="store_true", help="skip polling the live site")
    args = ap.parse_args()

    with tempfile.TemporaryDirectory() as tmp:
        missing = build.build(Path(tmp) / "dist")
    cfg = build.load_config()
    if missing:
        print("placeholders remain in site/site.json: " + ", ".join(missing), file=sys.stderr)
        if not args.allow_placeholders:
            print("ERROR: refusing to publish with placeholders. Fill them in, or pass --allow-placeholders "
                  "for an interim publish.", file=sys.stderr)
            return 1

    if not (CACHE / ".git").exists():
        subprocess.run(["git", "clone", "--quiet", args.repo, str(CACHE)], check=True)
    else:
        git("fetch", "--quiet", "origin")
        git("checkout", "--quiet", "main")
        git("reset", "--quiet", "--hard", "origin/main")

    target = CACHE / "site"
    if target.exists():
        shutil.rmtree(target)
    shutil.copytree(HERE, target, ignore=SKIP)
    git("add", "-A")
    if not git("status", "--porcelain"):
        print("nothing to publish: public repo already matches site/")
        return 0
    print(git("status", "--short"))
    if args.dry_run:
        print("dry run: not committing or pushing")
        return 0
    git("commit", "--quiet", "-m", args.message)
    git("push", "--quiet", "origin", "main")
    print("pushed; GitHub Actions will deploy Pages")

    if args.no_verify:
        return 0
    with tempfile.TemporaryDirectory() as tmp:
        build.build(Path(tmp) / "dist")
        expected = (Path(tmp) / "dist" / "sitemap.xml").read_text(encoding="utf-8").count("<loc>")
    ok = verify_live(cfg["base_url"], expected)
    print(("live site verified: " if ok else "WARNING: live site not yet updated: ") + cfg["base_url"] + "/")
    return 0 if ok else 2


if __name__ == "__main__":
    raise SystemExit(main())
