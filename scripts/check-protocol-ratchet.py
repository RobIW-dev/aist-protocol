#!/usr/bin/env python3
"""Monotonic protocol & HTML/JS looseness ratchet for aist-protocol.

Zero external dependencies (Python 3 stdlib only).

Usage:
    python scripts/check-protocol-ratchet.py [--base <git-ref>] [--json]
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
AIST_DIRS = ("templates", "examples")
HTML_DIRS = ("tools", "docs", "visual")
MD_DIRS = ("spec", "visual")

HTML_RULES: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("dynamicEval", re.compile(r"\b(?:eval|Function)\s*\(")),
    ("documentWrite", re.compile(r"\bdocument\.write\s*\(")),
    ("javascriptUrl", re.compile(r"""(?:href|src)\s*=\s*["']javascript:""", re.IGNORECASE)),
    ("todoMarkers", re.compile(r"\b(?:TODO|FIXME|XXX)\b")),
)

MD_LINK_RE = re.compile(r"!?\[[^\]]*\]\(([^)#\s]+)")

# Seeded to exact HEAD baseline; tighten monotonically as legacy looseness is removed.
BASELINE_CEILINGS: dict[str, int] = {
    "aistHeaderViolations": 0,
    "dynamicEval": 0,
    "documentWrite": 0,
    "javascriptUrl": 0,
    "todoMarkers": 0,
    "brokenLocalMdLinks": 0,
}


def empty_counts() -> dict[str, int]:
    return {k: 0 for k in BASELINE_CEILINGS}


def check_aist_text(text: str) -> int:
    stripped = text.lstrip("\ufeff \t\r\n")
    has_magic = stripped.startswith("@AIST/")
    has_header = "§HEADER" in text
    has_essence = "§ESSENCE" in text
    return 0 if (has_magic and has_header and has_essence) else 1


def count_html_text(text: str, totals: dict[str, int]) -> None:
    for key, pattern in HTML_RULES:
        totals[key] += len(pattern.findall(text))


def count_broken_md_links(md_path: Path, text: str) -> int:
    broken = 0
    for match in MD_LINK_RE.finditer(text):
        target = match.group(1).strip()
        if not target or target.startswith(("http://", "https://", "mailto:", "data:", "#")):
            continue
        resolved = (md_path.parent / target).resolve()
        if not resolved.exists():
            broken += 1
    return broken


def scan_working_tree() -> tuple[dict[str, int], int]:
    counts = empty_counts()
    file_count = 0

    for rel in AIST_DIRS:
        base = ROOT / rel
        if not base.exists():
            continue
        for p in sorted(base.rglob("*.aist")):
            file_count += 1
            text = p.read_text(encoding="utf-8")
            counts["aistHeaderViolations"] += check_aist_text(text)

    for rel in HTML_DIRS:
        base = ROOT / rel
        if not base.exists():
            continue
        for p in sorted(base.rglob("*.html")):
            file_count += 1
            text = p.read_text(encoding="utf-8")
            count_html_text(text, counts)

    md_files: list[Path] = sorted(ROOT.glob("*.md"))
    for rel in MD_DIRS:
        base = ROOT / rel
        if base.exists():
            md_files.extend(sorted(base.rglob("*.md")))

    for p in md_files:
        file_count += 1
        text = p.read_text(encoding="utf-8")
        counts["todoMarkers"] += len(HTML_RULES[3][1].findall(text))
        counts["brokenLocalMdLinks"] += count_broken_md_links(p, text)

    return counts, file_count


def scan_git_ref(base_ref: str) -> tuple[dict[str, int], int, str] | None:
    if not base_ref or set(base_ref) == {"0"}:
        return None
    try:
        merge_base = subprocess.check_output(
            ["git", "merge-base", base_ref, "HEAD"],
            cwd=ROOT,
            text=True,
            stderr=subprocess.DEVNULL,
        ).strip()
        if not merge_base:
            return None
        tree_files = subprocess.check_output(
            ["git", "ls-tree", "-r", "--name-only", merge_base],
            cwd=ROOT,
            text=True,
            stderr=subprocess.DEVNULL,
        ).splitlines()
    except (subprocess.SubprocessError, OSError):
        return None

    tree_set = set(tree_files)
    counts = empty_counts()
    file_count = 0

    for rel_str in tree_files:
        p = Path(rel_str)
        top = p.parts[0] if p.parts else ""
        is_aist = p.suffix == ".aist" and top in AIST_DIRS
        is_html = p.suffix == ".html" and top in HTML_DIRS
        is_md = p.suffix == ".md" and (len(p.parts) == 1 or top in MD_DIRS)
        if not (is_aist or is_html or is_md):
            continue
        try:
            text = subprocess.check_output(
                ["git", "show", f"{merge_base}:{rel_str}"],
                cwd=ROOT,
                text=True,
                encoding="utf-8",
                stderr=subprocess.DEVNULL,
            )
        except (subprocess.SubprocessError, UnicodeDecodeError):
            continue

        file_count += 1
        if is_aist:
            counts["aistHeaderViolations"] += check_aist_text(text)
        elif is_html:
            count_html_text(text, counts)
        elif is_md:
            counts["todoMarkers"] += len(HTML_RULES[3][1].findall(text))
            for match in MD_LINK_RE.finditer(text):
                target = match.group(1).strip()
                if not target or target.startswith(("http://", "https://", "mailto:", "data:", "#")):
                    continue
                norm = (p.parent / target).as_posix()
                # Normalize relative segments like ../
                parts: list[str] = []
                for seg in norm.split("/"):
                    if seg in ("", "."):
                        continue
                    if seg == ".." and parts:
                        parts.pop()
                    else:
                        parts.append(seg)
                resolved_rel = "/".join(parts)
                if resolved_rel not in tree_set and not any(
                    tf.startswith(resolved_rel + "/") for tf in tree_set
                ):
                    counts["brokenLocalMdLinks"] += 1

    return counts, file_count, merge_base


def main() -> int:
    parser = argparse.ArgumentParser(description="Monotonic protocol looseness ratchet")
    parser.add_argument("--base", default=None, help="Git ref for relative monotonic check")
    parser.add_argument("--json", action="store_true", help="Emit JSON report")
    args = parser.parse_args()

    counts, file_count = scan_working_tree()
    mode = "baseline-ceiling"
    limits = dict(BASELINE_CEILINGS)
    base_commit: str | None = None

    if args.base:
        base_scan = scan_git_ref(args.base)
        if base_scan is not None:
            limits, _, full_sha = base_scan
            mode = f"git-monotonic({args.base})"
            base_commit = full_sha[:12]
        elif not args.json:
            print(
                f"[ratchet] warning: could not resolve --base {args.base}; falling back to baseline ceilings",
                file=sys.stderr,
            )

    regressions = [
        {"metric": k, "current": counts[k], "allowed": limits[k], "delta": counts[k] - limits[k]}
        for k in BASELINE_CEILINGS
        if counts[k] > limits[k]
    ]

    report = {
        "mode": mode,
        "baseCommit": base_commit,
        "filesScanned": file_count,
        "counts": counts,
        "limits": limits,
        "regressions": regressions,
        "ok": len(regressions) == 0,
    }

    if args.json:
        print(json.dumps(report, indent=2))
    else:
        suffix = f" mergeBase={base_commit}" if base_commit else ""
        print(f"[protocol-ratchet] mode={mode} files={file_count}{suffix}")
        for k in BASELINE_CEILINGS:
            curr, lim = counts[k], limits[k]
            status = "FAIL" if curr > lim else ("IMPROVED" if curr < lim else "OK")
            print(f"  {k:<22} {curr:>4} / {lim:>4}  [{status}]")

    if regressions:
        if not args.json:
            print(
                f"[protocol-ratchet] FAILED: {len(regressions)} metric(s) increased above allowed ceiling.",
                file=sys.stderr,
            )
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
