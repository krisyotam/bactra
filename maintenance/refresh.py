#!/usr/bin/env python3
"""Mirror Bactra without deleting old pages, and verify a recovery bundle."""

import argparse
from collections import Counter
import fcntl
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

from collect import ESSENTIAL, collect, page_path, read_json, replay, saved_body
from discovery import YEAR, canonical, location, notebooks, permalinks
from fetch import digest, write

ROOT = Path(__file__).resolve().parents[1]
BASE_COMMIT = "926ecfbc56f46f7bef99610944921117b0e838ca"
SLUG = "krisyotam/bactra.org"
REPO_ID = 1454847695


def git(*args, path=None, env=None, data=None):
    result = subprocess.run(["git", *args], cwd=path or ROOT, input=data, env=env,
                            check=True, stdout=subprocess.PIPE, timeout=900)
    return result.stdout.decode().strip()


def api(resource, *args):
    result = subprocess.run(["gh", "api", "--hostname", "github.com",
                             f"repos/{SLUG}{resource}", *args],
                            stdout=subprocess.PIPE, check=True, timeout=60)
    return json.loads(result.stdout) if result.stdout.strip() else None


def gate(publish):
    allowed = {f"git@github.com:{SLUG}.git", f"https://github.com/{SLUG}.git"}
    for args in ((), ("--push",)):
        if git("remote", "get-url", "--all", *args, "origin") not in allowed:
            raise RuntimeError("Unexpected origin")
    repo = api("")
    if (repo["full_name"] != SLUG or repo["id"] != REPO_ID or repo["archived"]
            or not repo["permissions"]["admin"] or repo["default_branch"] != "main"):
        raise RuntimeError("Unexpected repository identity, permissions or branch")
    permission = "/actions/permissions"
    if api(permission)["enabled"] is not False:
        if publish:
            api(permission, "--method", "PUT", "-F", "enabled=false")
        if not publish or api(permission)["enabled"] is not False:
            raise RuntimeError("Cannot verify that GitHub Actions is disabled")


def head():
    if git("branch", "--show-current") != "main" or git("status", "--porcelain"):
        raise RuntimeError("Use a clean main checkout")
    git("merge-base", "--is-ancestor", BASE_COMMIT, "HEAD")
    return git("rev-parse", "HEAD")


def remote():
    return git("ls-remote", "--exit-code", "--refs", "origin", "refs/heads/main").split()[0]


def bundle(folder):
    """Replace the previous bundle only after proving an independent restore."""
    folder = folder.resolve()
    if folder.is_relative_to(ROOT):
        raise RuntimeError("Keep backups outside the checkout")
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    dest = folder / "bactra.bundle"
    tip = git("rev-parse", "refs/heads/main")
    if dest.exists():
        last = git("bundle", "list-heads", str(dest), "refs/heads/main").split()[0]
        git("merge-base", "--is-ancestor", last, tip)
        if last == tip:
            git("bundle", "verify", str(dest))
            return
    with tempfile.TemporaryDirectory(dir=folder, prefix=".verify-") as temp:
        new = Path(temp) / "new.bundle"
        test = Path(temp) / "restore.git"
        git("bundle", "create", str(new), "refs/heads/main")
        git("init", "--bare", "-q", "-b", "main", str(test))
        git("bundle", "verify", str(new), path=test)
        git("fetch", "--quiet", "--no-tags", str(new),
            "refs/heads/main:refs/heads/main", path=test)
        git("fsck", "--full", "--no-dangling", path=test)
        if git("rev-parse", "main", path=test) != tip:
            raise RuntimeError("Restored tip differs from the original")
        new.replace(dest)
    print(f"Verified independent backup of {tip[:12]} at {dest}", flush=True)


def coverage(root, state, records):
    """Report durable coverage separately from live HTTP failures."""
    def body(url):
        row = records.get(url, {})
        if row.get("sha256"):
            return saved_body(root, state, url, row)
        path = page_path(root, url)
        return path.read_bytes() if path.is_file() else b""

    listed = notebooks(body("/notebooks/"))
    posts = set()
    years = set()
    for url in records:
        if url.startswith("/weblog/") and location(url).endswith(".html"):
            links = permalinks(url, body(url))
            posts.update(links)
            if YEAR.fullmatch(url) and links:
                years.add(url.split("/")[2])
    print(f"{len(years)} annual indexes, {len(posts)} post permalinks, "
          f"{len(listed)} listed notebooks", flush=True)
    for section, urls in (("posts", posts), ("notebooks", listed)):
        missing = sorted(u for u in urls if not body(u))
        print(f"{section}: {len(urls)-len(missing)} saved, {len(missing)} missing", flush=True)
        for u in missing:
            print(f"Missing {u}", flush=True)
    return years, posts, listed


def proposed_tree(state, records, start):
    # Feed only validated bytes to Git. No checkout of a fetched repository,
    # no local preview files, no clean filters, and no path deletions.
    if not all(records.get(u, {}).get("sha256") for u in ESSENTIAL):
        raise RuntimeError("Required indexes unavailable. Preserve the last snapshot")
    entries = []
    counts = Counter()
    for url, row in sorted(records.items()):
        if not row.get("sha256"):
            counts["skipped"] += 1
            continue
        name = location(url)
        local = page_path(ROOT, url)
        if local.exists() and digest(local.read_bytes()) == row["sha256"]:
            counts["unchanged"] += 1
            continue
        data = saved_body(ROOT, state, url, row)
        oid = git("hash-object", "-w", "--stdin", data=data)
        entries.append(f"100644 blob {oid}\t{name}\0")
        counts["updated" if local.exists() else "added"] += 1
    print(dict(counts), flush=True)
    if not entries:
        return None
    with tempfile.TemporaryDirectory(dir=state) as temp:
        env = dict(os.environ, GIT_INDEX_FILE=str(Path(temp) / "index"))
        git("read-tree", start, env=env)
        git("update-index", "-z", "--index-info", data="".join(entries).encode(), env=env)
        tree = git("write-tree", env=env)
    diff = git("diff", "--name-only", "--no-renames", "--diff-filter=ADMT", start, tree)
    if len(diff.splitlines()) != len(entries) or git("diff", "--name-only", "--diff-filter=DT", start, tree):
        raise RuntimeError("Unexpected path changes. Stopping before publication")
    return tree


def finish(state, records):
    cache = read_json(state / "validators.json")
    cache.update({url: item for url, item in records.items() if "sha256" in item})
    write(state / "validators.json", json.dumps(cache, sort_keys=True).encode())
    (state / "progress.jsonl").replace(state / "last-run.jsonl")
    pending = state / "incoming"
    if pending.exists():
        shutil.rmtree(pending)


def refresh(state, backups, publish):
    start = head()
    gate(publish)
    if remote() != start:
        raise RuntimeError("Local and remote main differ. Review before continuing")
    if publish:
        bundle(backups)
    tracked = git("ls-files").splitlines()
    records = collect(ROOT, state, tracked)
    coverage(ROOT, state, records)
    tree = proposed_tree(state, records, start)
    if not tree:
        print("No content changes", flush=True)
        finish(state, records)
        return
    if not publish:
        print("Downloads are staged locally. Re-run with --publish to commit and push")
        return
    if head() != start or remote() != start:
        raise RuntimeError("Local or remote branch changed during collection")
    tip = git("commit-tree", tree, "-p", start, "-m", "Preserve new and revised Bactra pages")
    gate(True)
    git("-c", "push.followTags=false", "push", "--no-recurse-submodules", "origin",
        f"{tip}:refs/heads/main")
    if remote() != tip or head() != start:
        raise RuntimeError("Published tip or local checkout changed. Review before continuing")
    git("merge", "--quiet", "--ff-only", tip)
    bundle(backups)
    finish(state, records)
    print("Published and verified", tip, flush=True)


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    mode = cli.add_mutually_exclusive_group()
    mode.add_argument("--publish", action="store_true", help="commit, push and back up the result")
    mode.add_argument("--backup-only", action="store_true", help="verify a local backup without downloading")
    cli.add_argument("--backup-dir", type=Path, default=Path.home() / "backups/bactra")
    args = cli.parse_args()
    os.umask(0o077)
    os.environ.update(GIT_TERMINAL_PROMPT="0", GH_PROMPT_DISABLED="1")
    state = Path(git("rev-parse", "--absolute-git-dir")) / "bactra"
    state.mkdir(exist_ok=True)
    with (state / "lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        if args.backup_only:
            head()
            bundle(args.backup_dir)
        else:
            refresh(state, args.backup_dir, args.publish)


if __name__ == "__main__":
    try:
        main()
    except BlockingIOError:
        sys.exit("Bactra collection is already running")
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as exc:
        sys.exit(str(exc))
