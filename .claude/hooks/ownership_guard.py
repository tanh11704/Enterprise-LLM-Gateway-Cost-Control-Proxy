#!/usr/bin/env python3
"""PreToolUse hook: stop Claude from writing files the learner must write.

File tools are checked exactly. Shell commands are checked by pattern, so this
is a guardrail against habit, not a security boundary.
"""
import json
import os
import re
import sys

DEV_NULL = {"/dev/null", "/dev/stdout", "/dev/stderr"}


def to_regex(glob):
    out, i = "", 0
    while i < len(glob):
        if glob.startswith("**/", i):
            out, i = out + "(?:.*/)?", i + 3
        elif glob.startswith("**", i):
            out, i = out + ".*", i + 2
        elif glob[i] == "*":
            out, i = out + "[^/]*", i + 1
        else:
            out, i = out + re.escape(glob[i]), i + 1
    # macOS file systems usually ignore case
    return re.compile(out + r"\Z", re.IGNORECASE)


def load_rules(root):
    rules = []
    with open(os.path.join(root, ".mentor", "ownership.txt"), encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line and not line.startswith("#"):
                rules.append((not line.startswith("!"), to_regex(line.lstrip("!"))))
    return rules


def owned(path, root, cwd, rules):
    """Return the project-relative path if the learner owns it, else None."""
    full = os.path.realpath(os.path.join(cwd, os.path.expanduser(path)))
    rel = os.path.relpath(full, root).replace(os.sep, "/")
    if rel.startswith("../"):
        return None
    result = False
    for mine, rx in rules:
        # "rel/x" lets a bare directory match its own "/**" rule
        if rx.match(rel) or rx.match(rel + "/x"):
            result = mine
    return rel if result else None


WRITE_VERBS = re.compile(
    r"(?:^|[;&|(\n]\s*|\bxargs\s+|\bsudo\s+)"
    r"(?:tee|cp|mv|rm|dd|install|ln|truncate|touch|rsync"
    r"|sed\s+(?:\S+\s+)*?-[a-zA-Z]*i|perl\s+(?:\S+\s+)*?-[a-zA-Z]*i"
    r"|git\s+(?:checkout|restore|rm|mv))\b"
)
SCRIPT_WRITE = re.compile(r"\b(?:python3?|node|ruby|perl|jshell)\b[\s\S]*(?:write|open\s*\()", re.I)
PATCH = re.compile(r"(?:^|[;&|\n]\s*)(?:patch|git\s+(?:apply|am))\b")
REDIRECT = re.compile(r"(?<![0-9&])(?:[12&])?>{1,2}\|?\s*([\"']?)([^\s\"';&|<>()]+)\1")


def check_shell(cmd, root, cwd, rules):
    if PATCH.search(cmd):
        return "a patch (its targets cannot be checked)"
    targets = [m.group(2) for m in REDIRECT.finditer(cmd) if m.group(2) not in DEV_NULL]
    if WRITE_VERBS.search(cmd) or SCRIPT_WRITE.search(cmd):
        targets += re.findall(r"[\w.~/@+-]+", cmd)
    here = cwd
    moved = re.match(r"\s*cd\s+[\"']?([^\s\"';&|]+)", cmd)
    if moved:
        here = os.path.join(cwd, os.path.expanduser(moved.group(1)))
    for t in targets:
        for base in {cwd, here}:
            if "/" in t or "." in t or base != cwd:
                hit = owned(t, root, base, rules)
                if hit and hit != ".":
                    return hit
    return None


def deny(what):
    print(json.dumps({"hookSpecificOutput": {
        "hookEventName": "PreToolUse",
        "permissionDecision": "deny",
        "permissionDecisionReason": (
            f"The learner owns {what} (.mentor/ownership.txt). Do not retry or work around this, "
            "and do not paste the full solution in chat. Coach instead: ask one question, name one "
            "concept, or describe one test that would fail."),
    }}))


def main():
    data = json.load(sys.stdin)
    root = os.path.realpath(os.environ.get("CLAUDE_PROJECT_DIR") or data["cwd"])
    cwd = data.get("cwd") or root
    rules = load_rules(root)
    args = data.get("tool_input") or {}
    if data.get("tool_name") == "Bash":
        hit = check_shell(args.get("command", ""), root, cwd, rules)
    else:
        path = args.get("file_path") or args.get("notebook_path")
        hit = owned(path, root, cwd, rules) if path else None
    if hit:
        deny(hit)


if __name__ == "__main__":
    try:
        main()
    except Exception as e:  # exit 2 blocks; any other failure would let the write through
        print(f"ownership_guard failed, so the write is blocked: {e!r}", file=sys.stderr)
        sys.exit(2)
