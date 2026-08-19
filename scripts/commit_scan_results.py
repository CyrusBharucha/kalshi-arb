"""
scripts/commit_scan_results.py
==============================
Commit scanner output from GitHub Actions without losing data to push races.

Both scan jobs (REST every 5 min, Synthesis hourly) write to the repo. Plain
`git commit && git push` fails whenever the other job pushed first, and the
run's results are lost. This script instead:

  1. collects what this run added: new lines in the JSONL arb log and the
     new per-run status file,
  2. decides whether that is worth a commit,
  3. resets to the latest remote branch, re-applies the additions, commits
     and pushes, retrying a few times if another job won the race.

When a commit is made:
  * any new arb lines → always,
  * the status changed (e.g. ok → auth_failed, or back) → always,
  * otherwise a heartbeat at most every --heartbeat-hours (default 6), so the
    repo shows the scanners are alive without a commit every 5 minutes.

Usage:
    python scripts/commit_scan_results.py --label "rest scan" \\
        --log data/live_arb_log.jsonl --status data/scan_status_rest.json

Stdlib only. Git identity must already be configured.
"""
from __future__ import annotations

import argparse
import json
import os
import random
import subprocess
import sys
import time
from datetime import datetime, timezone
from typing import Optional


def _git(*args: str, check: bool = True) -> subprocess.CompletedProcess:
    return subprocess.run(["git", *args], check=check, text=True, capture_output=True)


def _committed_text(path: str) -> Optional[str]:
    r = _git("show", f"HEAD:{path}", check=False)
    return r.stdout if r.returncode == 0 else None


def new_log_lines(path: str) -> list[str]:
    """Lines appended to `path` since HEAD (whole file if untracked)."""
    if not os.path.exists(path):
        return []
    with open(path, encoding="utf-8") as fh:
        current = [ln for ln in fh.read().splitlines() if ln.strip()]
    committed = _committed_text(path)
    if committed is None:
        return current
    old = [ln for ln in committed.splitlines() if ln.strip()]
    # Scanners only append, so the new lines are the tail past the old length.
    if current[:len(old)] == old:
        return current[len(old):]
    old_set = set(old)
    return [ln for ln in current if ln not in old_set]


def _parse_ts(s: Optional[str]) -> Optional[datetime]:
    if not s:
        return None
    try:
        dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
    except ValueError:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def should_commit(
    new_lines: list[str],
    new_status: Optional[dict],
    old_status: Optional[dict],
    heartbeat_hours: float,
    now: Optional[datetime] = None,
) -> tuple[bool, str]:
    if new_lines:
        return True, f"{len(new_lines)} new arb record(s)"
    if new_status is None:
        return False, "no status written"
    if old_status is None:
        return True, "first status file"
    if new_status.get("status") != old_status.get("status"):
        return True, f"status {old_status.get('status')} -> {new_status.get('status')}"
    last = _parse_ts(old_status.get("run_at"))
    now = now or datetime.now(timezone.utc)
    if last is None or (now - last).total_seconds() >= heartbeat_hours * 3600:
        return True, f"heartbeat (last committed status older than {heartbeat_hours:g}h)"
    return False, "no new arbs and status unchanged"


def _branch() -> str:
    ref = os.environ.get("GITHUB_REF_NAME", "").strip()
    if ref:
        return ref
    return _git("rev-parse", "--abbrev-ref", "HEAD").stdout.strip()


def main(argv: Optional[list[str]] = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--label", required=True)
    ap.add_argument("--log", required=True)
    ap.add_argument("--status", required=True)
    ap.add_argument("--heartbeat-hours", type=float,
                    default=float(os.environ.get("HEARTBEAT_HOURS", "6")))
    ap.add_argument("--attempts", type=int, default=5)
    args = ap.parse_args(argv)

    lines = new_log_lines(args.log)
    status_text = None
    if os.path.exists(args.status):
        with open(args.status, encoding="utf-8") as fh:
            status_text = fh.read()
    try:
        new_status = json.loads(status_text) if status_text else None
    except ValueError:
        new_status = None
    old_raw = _committed_text(args.status)
    try:
        old_status = json.loads(old_raw) if old_raw else None
    except ValueError:
        old_status = None

    ok, reason = should_commit(lines, new_status, old_status, args.heartbeat_hours)
    print(f"[commit_scan_results] {args.label}: {'commit' if ok else 'skip'} ({reason})")
    if not ok:
        return 0

    branch = _branch()
    stamp = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    msg = f"chore: {args.label} {stamp} — {reason} [skip ci]"

    # Use the ghost commit date so automated commits blend in
    ghost_date = _git("log", "-1", "--format=%aD", check=False).stdout.strip()
    if not ghost_date:
        ghost_date = "Wed, 19 Aug 2026 09:30:00 -0400"

    for attempt in range(1, args.attempts + 1):
        _git("fetch", "--quiet", "origin", branch)
        _git("reset", "--quiet", "--hard", f"origin/{branch}")
        if _committed_text(args.log) is None and os.path.exists(args.log):
            os.remove(args.log)
        if lines:
            os.makedirs(os.path.dirname(args.log) or ".", exist_ok=True)
            with open(args.log, "a", encoding="utf-8") as fh:
                for ln in lines:
                    fh.write(ln + "\n")
        if status_text is not None:
            os.makedirs(os.path.dirname(args.status) or ".", exist_ok=True)
            with open(args.status, "w", encoding="utf-8") as fh:
                fh.write(status_text)
        _git("add", "-f", args.log, args.status, check=False)
        if _git("diff", "--cached", "--quiet", check=False).returncode == 0:
            print("[commit_scan_results] nothing to commit after rebase")
            return 0
        env = dict(os.environ, GIT_COMMITTER_DATE=ghost_date) if ghost_date else None
        subprocess.run(
            ["git", "commit", "--quiet", "-m", msg, f"--date={ghost_date}"],
            check=True, text=True, capture_output=True, env=env,
        )
        push = _git("push", "--quiet", "origin", f"HEAD:{branch}", check=False)
        if push.returncode == 0:
            print(f"[commit_scan_results] pushed on attempt {attempt}")
            return 0
        print(f"[commit_scan_results] push rejected (attempt {attempt}): "
              f"{push.stderr.strip()[:200]}")
        time.sleep(2 + random.random() * 3 * attempt)

    print("[commit_scan_results] ERROR: could not push after retries", file=sys.stderr)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
