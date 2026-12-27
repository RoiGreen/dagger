"""
Data update, run by Windows Task Scheduler ("NBA Fantasy Daily Update") with pythonw.exe, so there is no console
window to be closed half way: every 3 hours from 09:00, when Roi logs on, and when the computer wakes from sleep.

    pythonw run_daily.py        (or: python run_daily.py, to run it by hand)

Steps: git pull -> daily_update.py (game logs, schedule, rosters, headshots, injuries, positions, logos)
-> build_dashboard.py -> commit and push the website. Every line goes to logs/daily_update.log as it happens.
(run_daily.ps1 does the same from PowerShell; the scheduled task uses this file.)
"""

import os
import shutil
import stat
import subprocess
import sys
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).parent
LOG = HERE / "logs" / "daily_update.log"
PY = str(Path(sys.executable).with_name("python.exe"))  # the console python, run without a window
ENV = dict(os.environ, PYTHONIOENCODING="utf-8", PYTHONUNBUFFERED="1", GIT_TERMINAL_PROMPT="0")
NO_WINDOW = 0x08000000  # CREATE_NO_WINDOW


def log(message: str) -> None:
    with LOG.open("a", encoding="utf-8") as f:
        f.write(f"{datetime.now():%Y-%m-%d %H:%M:%S}  {message}\n")


def run(label: str, args: list[str], check: bool = True) -> int:
    log(f"{label}...")
    p = subprocess.Popen(args, cwd=HERE, env=ENV, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                         text=True, encoding="utf-8", errors="replace", creationflags=NO_WINDOW)
    with LOG.open("a", encoding="utf-8") as f:
        for line in p.stdout:
            f.write(line)
            f.flush()
    code = p.wait()
    if check and code != 0:
        log(f"{label} failed (exit {code})")
        sys.exit(1)  # the task retries a failed run after 15 minutes
    return code


def clear_rebase() -> bool:
    """Remove a .git/rebase-merge / rebase-apply left by a cut-off pull. OneDrive may mark the folder read-only, and
    Windows then refuses to delete it (silently, with ignore_errors), so every attribute is cleared first."""
    found = False
    for d in ("rebase-merge", "rebase-apply"):
        path = HERE / ".git" / d
        if not path.exists():
            continue
        found = True
        def unlock(func, p, _exc):
            os.chmod(p, stat.S_IWRITE)
            func(p)
        for root, dirs, files in os.walk(path):
            for n in dirs + files:
                os.chmod(os.path.join(root, n), stat.S_IWRITE)
        os.chmod(path, stat.S_IWRITE)
        try:
            shutil.rmtree(path, onerror=unlock)
        except OSError as e:
            log(f"could not remove .git/{d}: {e}")
    return found


def main() -> None:
    LOG.parent.mkdir(exist_ok=True)
    # Keep the log short: the last ~400 lines are enough to see what happened
    if LOG.exists():
        lines = LOG.read_text(encoding="utf-8", errors="replace").splitlines()
        if len(lines) > 600:
            LOG.write_text("\n".join(lines[-400:]) + "\n", encoding="utf-8")
    log("start")
    # The data files and the built pages are made again by this run: a copy left over from a run that stopped half way
    # (or a pull that stopped on a conflict over them) is dropped first, so it can never block the pull again.
    # Hand edits elsewhere (the template, the scripts) are kept by the autostash.
    # A git that crashed (or was cut off by OneDrive / sleep) leaves .git/index.lock behind, and every later git call
    # fails on it. A lock over 30 minutes old belongs to no running git: it goes.
    lock = HERE / ".git" / "index.lock"
    if lock.exists() and datetime.now().timestamp() - lock.stat().st_mtime > 1800:
        lock.unlink()
        log("removed a stale .git/index.lock")
    # A pull that was cut off mid-rebase (sleep, OneDrive) leaves .git/rebase-merge behind, and every later pull refuses
    # to start. The rebase is dropped; a data commit of that run that never went up goes too (this run pulls and builds
    # the data again), but only when every unpushed commit is such a data commit - a hand-made one is kept.
    git = lambda *a: subprocess.run(["git", *a], cwd=HERE, env=ENV, creationflags=NO_WINDOW, capture_output=True, text=True)
    if any((HERE / ".git" / d).exists() for d in ("rebase-merge", "rebase-apply")):
        git("rebase", "--abort")
        clear_rebase()
        log("dropped a rebase left half way")
        git("fetch", "-q")
        mine = git("log", "--format=%s", "origin/main..HEAD").stdout.split("\n")
        mine = [m for m in mine if m.strip()]
        if mine and all(m.startswith("Daily data update") for m in mine):
            git("checkout", "-q", "--", "nba_2026_27", "docs", "draft_dashboard.html", "nba_2025_26/schedule_2026_27.csv")
            git("reset", "-q", "--keep", "origin/main")
            log(f"dropped {len(mine)} unpushed data commit(s): this run makes the data again")
    subprocess.run(["git", "reset", "-q"], cwd=HERE, env=ENV, creationflags=NO_WINDOW)
    subprocess.run(["git", "checkout", "-q", "--", "nba_2026_27", "docs", "draft_dashboard.html",
                    "nba_2025_26/schedule_2026_27.csv"], cwd=HERE, env=ENV, creationflags=NO_WINDOW)
    run("sync",["git", "pull", "-q", "--rebase", "--autostash"])  # the cloud refreshes injuries during the day
    run("pull data", [PY, "daily_update.py"])
    # ESPN's box score for a game the NBA saved short of its final score (a failure here never stops the update)
    subprocess.run([PY, "boxscores_espn.py"], cwd=HERE, env=ENV, creationflags=NO_WINDOW)
    run("build", [PY, "build_dashboard.py"])
    # the schedule (results), rosters, new photos and logos go up too: the cloud update rebuilds the site from them
    subprocess.run(["git", "add", "-A", "--", "nba_2026_27", "docs", "draft_dashboard.html", "nba_2025_26/schedule_2026_27.csv",
                    "nba_2025_26/player_index_2026_27.csv", "nba_2025_26/headshots_hd", "nba_2025_26/team_logos"],
                   cwd=HERE, env=ENV, creationflags=NO_WINDOW)
    if subprocess.run(["git", "diff", "--cached", "--quiet"], cwd=HERE, env=ENV, creationflags=NO_WINDOW).returncode == 0:
        log("no new data")
    else:
        run("commit", ["git", "commit", "-q", "-m", f"Daily data update {datetime.now():%Y-%m-%d %H:%M}"])
        # the cloud may have pushed meanwhile: where both changed the same file (the built page, injuries), this run's
        # version wins, since it was pulled and built just now (-X theirs keeps the commit being replayed = ours)
        if clear_rebase():  # one may have appeared during the run (OneDrive brings a deleted folder back)
            log("removed a leftover rebase folder before the sync")
        run("sync", ["git", "pull", "-q", "--rebase", "-X", "theirs", "--autostash"])
        run("push", ["git", "push", "-q"])
        log("pushed")
    log("done")


if __name__ == "__main__":
    main()
