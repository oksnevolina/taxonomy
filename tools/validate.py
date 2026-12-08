"""Check the YAML files against the taxonomy rules.

    py tools/validate.py                  check the files, and the rules against the latest version tag
    py tools/validate.py --against v1.1   compare with a specific version
    py tools/validate.py --against none   only check the files on their own
    py tools/validate.py --install-hook   run this check automatically before every commit

Errors must be fixed (and block a commit once the hook is installed). Warnings are advisory.
"""
from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

import yaml

from build import ROOT, flatten, latest_tag, load_at

KEYS = {"code", "name", "scope", "sensitive", "status", "replaced_by", "order", "children"}
CODE = re.compile(r"\d{2}(\.\d{2})*")


# ---------------------------------------------------------------- reading, with line numbers
class _Loader(yaml.SafeLoader):
    pass


def _mapping(loader, node, deep=False):
    seen, code_text = {}, None
    for key_node, value_node in node.value:
        key = key_node.value
        if key in seen:
            loader.duplicates.append((key, key_node.start_mark.line + 1))
        seen[key] = True
        if key == "code" and isinstance(value_node, yaml.ScalarNode):
            code_text = value_node.value          # as typed, before YAML turns 01.10 into 1.1
    m = yaml.SafeLoader.construct_mapping(loader, node, deep=deep)
    m["__line__"] = node.start_mark.line + 1
    m["__code_text__"] = code_text
    return m


_Loader.add_constructor(yaml.resolver.BaseResolver.DEFAULT_MAPPING_TAG, _mapping)


def read_file(path: Path, problems):
    loader = _Loader(path.read_text(encoding="utf-8"))
    loader.duplicates = []
    try:
        data = loader.get_single_data()
    except yaml.YAMLError as e:
        mark = getattr(e, "problem_mark", None)
        where = f"line {mark.line + 1}" if mark else "?"
        problems.error(path.name, where, f"not valid YAML: {getattr(e, 'problem', e)}")
        return None
    finally:
        loader.dispose()
    for key, line in loader.duplicates:
        problems.error(path.name, f"line {line}", f"'{key}' appears twice in the same node")
    if not isinstance(data, dict):
        problems.error(path.name, "line 1", "expected one L1 node at the top of the file")
        return None
    return data


# ---------------------------------------------------------------- problems
class Problems:
    def __init__(self):
        self.errors, self.warnings = [], []

    def error(self, file, where, text):
        self.errors.append(f"{file}  {where}: {text}")

    def warn(self, file, where, text):
        self.warnings.append(f"{file}  {where}: {text}")


def _s(v):
    return None if v is None else (str(v).strip() or None)


# ---------------------------------------------------------------- checks on the files
def check_files(problems: Problems) -> dict[str, dict]:
    """Walk every file; return {code: node record} for the cross-checks."""
    nodes: dict[str, dict] = {}
    files = sorted(ROOT.glob("*.yaml"))
    if not files:
        problems.error("-", "-", "no .yaml files found")

    for path in files:
        data = read_file(path, problems)
        if data is None:
            continue

        def walk(node, parent):
            line = f"line {node.get('__line__', '?')}"
            raw_code = node.get("code")
            code = _s(raw_code)
            name = _s(node.get("name"))
            if raw_code is not None and not isinstance(raw_code, str):
                code = _s(node.get("__code_text__")) or code      # check the code as typed
                problems.error(path.name, line, f"{code} {name or ''}: put the code in quotes: code: \"{code}\" "
                                                f"(without them YAML reads {code} as the number {raw_code})")
            label = f"{code or '?'} {name or ''}".strip()
            if not code:
                problems.error(path.name, line, "node has no code")
            if not name:
                problems.error(path.name, line, f"{code or 'node'} has no name")
            elif " > " in name:
                problems.error(path.name, line, f"{label}: name must not contain ' > '")
            for key in sorted(k for k in node if k not in KEYS and not k.startswith("__")):
                problems.error(path.name, line, f"{label}: unknown field '{key}'")

            if code:
                if not CODE.fullmatch(code):
                    problems.error(path.name, line, f"{label}: code must be two digits per level, e.g. 05.01.08")
                elif parent is None and not re.fullmatch(r"\d{2}", code):
                    problems.error(path.name, line, f"{label}: an L1 code is two digits, e.g. 05")
                elif parent is not None and parent["code"] and not re.fullmatch(
                        re.escape(parent["code"]) + r"\.\d{2}", code):
                    problems.error(path.name, line,
                                   f"{label}: sits under {parent['code']}, so its code must be {parent['code']}.NN "
                                   f"(nodes are never moved - retire it and add a new one)")
                if code in nodes:
                    other = nodes[code]
                    problems.error(path.name, line, f"{label}: code {code} is already used "
                                                    f"({other['file']} line {other['line']})")
            if parent is None and code and not path.name.startswith(f"{code}_"):
                problems.warn(path.name, line, f"file name should start with {code}_")

            order = node.get("order")
            if order is not None and (not isinstance(order, int) or isinstance(order, bool) or order < 1):
                problems.error(path.name, line, f"{label}: order must be a whole number from 1, e.g. order: 3")

            status = _s(node.get("status")) or "active"
            replaced_by = _s(node.get("replaced_by"))
            if status not in ("active", "retired"):
                problems.error(path.name, line, f"{label}: status must be 'retired' (or left out)")
            if status == "retired" and not replaced_by:
                problems.error(path.name, line, f"{label}: a retired node needs replaced_by")
            if status != "retired" and replaced_by:
                problems.error(path.name, line, f"{label}: replaced_by is only for retired nodes")
            if status == "active" and parent is not None and parent["status"] == "retired":
                problems.error(path.name, line, f"{label}: active node under retired {parent['code']} "
                                                f"- retire it too")

            rec = {"code": code, "name": name, "status": status, "replaced_by": replaced_by,
                   "parent": parent["code"] if parent else None, "file": path.name, "line": node.get("__line__")}
            if code and code not in nodes:
                nodes[code] = rec
            children = node.get("children")
            if children is not None and not isinstance(children, list):
                problems.error(path.name, line, f"{label}: children must be a list ('- code: ...' items)")
                return
            siblings, orders = {}, {}
            for child in children or []:
                if not isinstance(child, dict):
                    problems.error(path.name, line, f"{label}: a child is not a node: {child!r}")
                    continue
                walk(child, rec)
                cname, cstatus = _s(child.get("name")), _s(child.get("status")) or "active"
                if cname and cstatus == "active":
                    key = cname.lower()
                    if key in siblings:
                        problems.warn(path.name, f"line {child.get('__line__', '?')}",
                                      f"two active nodes named '{cname}' under {label}")
                    siblings[key] = True
                o = child.get("order")
                if isinstance(o, int) and not isinstance(o, bool):
                    if o in orders:
                        problems.warn(path.name, f"line {child.get('__line__', '?')}",
                                      f"order {o} is used twice under {label} ({orders[o]} and {_s(child.get('code'))})")
                    orders[o] = _s(child.get("code"))
                    if o > len(children):
                        problems.warn(path.name, f"line {child.get('__line__', '?')}",
                                      f"order {o} is past the end ({len(children)} nodes under {label}) - shown last")

        walk(data, None)
    return nodes


def check_replacements(nodes, problems):
    for code, r in nodes.items():
        if r["status"] != "retired" or not r["replaced_by"]:
            continue
        where = f"line {r['line']}"
        seen, target = {code}, r["replaced_by"]
        while True:
            t = nodes.get(target)
            if t is None:
                problems.error(r["file"], where, f"{code} {r['name']}: replaced_by {target} does not exist")
                break
            if t["status"] == "active":
                break
            if target in seen:
                problems.error(r["file"], where, f"{code} {r['name']}: replaced_by goes round in a loop")
                break
            seen.add(target)
            target = t["replaced_by"]


# ---------------------------------------------------------------- checks against the last version
def check_against(ref, nodes, problems):
    for old in flatten(load_at(ref)):
        code = old["code"]
        if not code:
            continue
        now = nodes.get(code)
        if now is None:
            problems.error("-", "-", f"{code} {old['name']} was in {ref} but is gone - nodes are never "
                                     f"deleted or recoded; put it back and retire it instead")
        elif old["status"] == "retired" and now["status"] == "active":
            problems.error(now["file"], f"line {now['line']}", f"{code} {now['name']} was retired in {ref} "
                                                                 f"and cannot become active again")


# ---------------------------------------------------------------- hook
HOOK = """#!/bin/sh
# Installed by: py tools/validate.py --install-hook
# Stops a commit when the taxonomy breaks the rules. Skip once with: git commit --no-verify
py tools/validate.py || {
  echo ""
  echo "Commit stopped: fix the errors above and commit again."
  exit 1
}
"""


def install_hook():
    hooks = ROOT / ".git" / "hooks"
    if not hooks.is_dir():
        raise SystemExit("No .git folder here - run this from the repository")
    path = hooks / "pre-commit"
    if path.exists() and "validate.py" not in path.read_text(encoding="utf-8", errors="ignore"):
        raise SystemExit(f"{path} already exists and was not made by this tool - not overwritten")
    path.write_bytes(HOOK.encode("utf-8"))      # LF line endings, as sh expects
    path.chmod(0o755)
    print(f"Installed {path}. Every commit now runs the check first.")


# ---------------------------------------------------------------- main
def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--against", help="version tag to check the rules against (default: latest; 'none' to skip)")
    ap.add_argument("--install-hook", action="store_true", help="run this check before every commit")
    a = ap.parse_args(argv)
    if a.install_hook:
        install_hook()
        return 0

    problems = Problems()
    nodes = check_files(problems)
    check_replacements(nodes, problems)
    ref = None if a.against == "none" else (a.against or latest_tag())
    if ref:
        check_against(ref, nodes, problems)

    for e in problems.errors:
        print(f"ERROR    {e}")
    for w in problems.warnings:
        print(f"warning  {w}")
    active = sum(r["status"] == "active" for r in nodes.values())
    print(f"{active} active, {len(nodes) - active} retired - {len(problems.errors)} error(s), "
          f"{len(problems.warnings)} warning(s)" + (f" - rules checked against {ref}" if ref else ""))
    return 1 if problems.errors else 0


if __name__ == "__main__":
    sys.exit(main())
