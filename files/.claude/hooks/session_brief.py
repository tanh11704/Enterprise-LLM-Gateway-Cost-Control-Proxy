#!/usr/bin/env python3
"""SessionStart hook: tell Claude which ticket is open and what is missing."""
import os
import re
import subprocess

root = os.environ.get("CLAUDE_PROJECT_DIR") or os.getcwd()


def git(*args):
    try:
        r = subprocess.run(["git", "-C", root, *args], capture_output=True, text=True, timeout=5)
        return r.stdout.strip() if r.returncode == 0 else ""
    except (OSError, subprocess.SubprocessError):
        return ""


def read(rel):
    try:
        with open(os.path.join(root, rel), encoding="utf-8") as f:
            return f.read()
    except OSError:
        return None


lines = ["Mentor brief (facts from the repository):"]
branch = git("branch", "--show-current")
m = re.fullmatch(r"ticket/((?:TICKET|INF)-\d{2})", branch)
if m:
    note = read(f"docs/decisions/{m[1]}.md")
    state = "missing" if note is None else "has unfilled TODOs" if "TODO" in note else "filled in"
    lines.append(f"- Open ticket: {m[1]}. Decision note: {state}.")
    if state != "filled in":
        lines.append("- Before any coding help, get the learner to finish the note. Do not write it for them.")
else:
    lines.append(f"- No ticket branch is checked out (branch: {branch or 'none'}).")
if read("docs/PRD.md") is None:
    lines.append("- docs/PRD.md is missing. Ask the learner to add it, because reviews depend on it.")
rows = [r for r in (read(".mentor/scorecard.md") or "").splitlines() if re.match(r"\|\s*\d{4}-", r)]
for r in rows[:3]:
    lines.append(f"- Recent score: {r}")
print("\n".join(lines))
