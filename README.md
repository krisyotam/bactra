# Bactra

An independent preservation copy of [Cosma Shalizi’s website](https://bactra.org/).
The original site is the source of record. The writing and linked materials
belong to their respective authors.

| Collection | Archived files | Original |
| --- | --- | --- |
| Three-Toed Sloth | [Weblog](weblog/) and [RSS](weblog/index.rss) | [bactra.org/weblog](https://bactra.org/weblog/) |
| Notebooks | [Notebooks](notebooks/) and [RSS](notebooks/index.rss) | [bactra.org/notebooks](https://bactra.org/notebooks/) |
| The Bactra Review | [Reviews](reviews/) | [bactra.org/reviews](https://bactra.org/reviews/) |
| Research | [Research](research/) | [bactra.org/research](https://bactra.org/research/) |
| Teaching | [Teaching](teaching/) | [bactra.org/teaching](https://bactra.org/teaching/) |

The mirror preserves source bytes, including the original links and character
encodings. Directory URLs map to `index.html`. Some links still point to the
live site. External sites, software downloads and duplicate calendar views
fall outside the collection.

## History

Each published refresh is a new commit on `main`. Missing links and error
responses never remove a saved page. Use a file’s History view or inspect it
in Git.

```sh
git log --follow -- weblog/356.html
git log --follow -- notebooks/index.html
git show 926ecfb:weblog/index.html
```

The [original Wayback capture](https://github.com/krisyotam/bactra.org/tree/6ac48dced2284109d24af0045e9bb6b27c3a7e3c/site)
and the [April 2026 mirror](https://github.com/krisyotam/bactra.org/tree/926ecfbc56f46f7bef99610944921117b0e838ca)
remain in Git. The first recovery restored 447 posts and 112 notebook pages
from the older capture by matching their own permalink or feed URL.
The 2004 annual weblog URL returned 404 during collection. Individual posts
from that year remain accessible through links between entries.

## Refresh and recovery

Use a clean checkout of `krisyotam/bactra.org` with Python 3.10+, Git and the
GitHub CLI. The [updater](maintenance/refresh.py) verifies the destination
and requires GitHub Actions to be disabled. It takes a lock and respects
[Bactra’s robots rules](https://bactra.org/robots.txt), including a minimum
ten-second interval between requests. A full pass takes several hours.

```sh
python3 -B -m unittest discover -s maintenance
python3 -B maintenance/refresh.py --backup-only
python3 -B maintenance/refresh.py
python3 -B maintenance/refresh.py --publish
```

The default command collects pages under the Git directory for inspection.
Use `--publish` to resume and publish. The collector follows first-party
links from indexes, annual weblog pages and individual entries. It uses
conditional requests for known content and compares bytes before staging
a change. A journal in `.git/bactra/` lets an interrupted run resume.
Unchanged runs produce no commit. The [user crontab entry](maintenance/bactra.cron)
specifies a weekly run on Saturday at 03:31.

The default recovery bundle is `$HOME/backups/bactra/bactra.bundle`.
Use `--backup-dir` to put it on separate storage. Each replacement must
include the previous tip and pass a test restore and a full Git integrity
check. Keep an additional copy offline. To restore from the bundle into a
new directory, run

```sh
git clone --branch main "$HOME/backups/bactra/bactra.bundle" recovered-bactra
git -C recovered-bactra fsck --full
```
