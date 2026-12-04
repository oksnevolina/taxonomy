"""Next free Node ID under a parent.

    py tools/next_code.py 05.01      next code under 05.01 (e.g. 05.01.08)
    py tools/next_code.py            next new L1 (e.g. 31)

A code is never reused: retired nodes count as taken, and so do codes that
appear in any earlier version (tag), even if they were wrongly deleted since.
"""
from __future__ import annotations

import argparse
import re

from build import code_key, flatten, git, load_at, load_working


def taken_codes() -> set[str]:
    codes = {r["code"] for r in flatten(load_working())}
    for tag in git("tag").split():
        codes |= {r["code"] for r in flatten(load_at(tag))}
    return {c for c in codes if c}


def next_code(parent: str | None, codes: set[str]) -> str:
    prefix = f"{parent}." if parent else ""
    pattern = re.compile(re.escape(prefix) + r"(\d{2})")
    used = [int(m.group(1)) for c in codes if (m := pattern.fullmatch(c))]
    n = max(used, default=0) + 1
    if n > 99:
        raise SystemExit(f"{parent or 'The top level'} already has 99 children")
    return f"{prefix}{n:02d}"


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("parent", nargs="?", help="parent code, e.g. 05.01 (leave out for a new L1)")
    a = ap.parse_args(argv)

    nodes = {r["code"]: r for r in flatten(load_working())}
    parent = a.parent.strip() if a.parent else None
    if parent:
        node = nodes.get(parent)
        if node is None:
            raise SystemExit(f"There is no node {parent} in the current tree")
        if node["status"] != "active":
            raise SystemExit(f"{parent} {node['name']} is retired - add new nodes under "
                             f"{node['replaced_by'] or 'an active node'} instead")
    code = next_code(parent, taken_codes())
    where = f"under {parent} {nodes[parent]['full_path']}" if parent else "as a new L1 (new file)"
    print(f"{code}  - next free code {where}")
    siblings = sorted((c for c in nodes if nodes[c]["parent"] == parent), key=code_key)
    if siblings:
        print(f"         existing: {siblings[0]} ... {siblings[-1]} ({len(siblings)} nodes, retired included)")


if __name__ == "__main__":
    main()
