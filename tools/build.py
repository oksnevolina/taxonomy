"""Build the taxonomy viewer (HTML) and an Excel export from the YAML files.

    py tools/build.py                  on main: the whole tree; on a review branch
                                       (NN_...): only category NN
    py tools/build.py --all            the whole tree, on any branch
    py tools/build.py --only 07 14     only these categories, on any branch
    py tools/build.py --since v1.1     compare with a specific tag or commit

Writes output/taxonomy_<branch>.html and .xlsx (one pair per branch; --only adds _only_NN). Changes since the
compared version are marked in both (added, renamed, retired, updated).
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import re
import subprocess
import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
TEMPLATE = Path(__file__).resolve().parent / "template.html"
OUT = ROOT / "output"

# change types, in report order; the last two break the rules
ORDER = ["Added", "Renamed", "Retired", "Updated", "Deleted", "Un-retired"]
FIELDS = (("scope", "scope"), ("sensitive", "sensitive"), ("replaced_by", "replaced by"), ("order", "order"))


# ---------------------------------------------------------------- reading
def git(*args: str) -> str:
    r = subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True, encoding="utf-8")
    if r.returncode:
        raise RuntimeError(r.stderr.strip() or f"git {' '.join(args)} failed")
    return r.stdout


def parse(files) -> list[dict]:
    roots = []
    for name, text in sorted(files):
        data = yaml.safe_load(text)
        if not isinstance(data, dict):
            raise SystemExit(f"{name}: expected one L1 node at the top of the file")
        roots.append(data)
    return roots


def load_working() -> list[dict]:
    return parse((p.name, p.read_text(encoding="utf-8")) for p in ROOT.glob("*.yaml"))


def load_at(ref: str) -> list[dict]:
    names = [n for n in git("ls-tree", "--full-tree", "--name-only", ref).splitlines() if n.endswith(".yaml")]
    return parse((n, git("show", f"{ref}:{n}")) for n in names)


def latest_tag() -> str | None:
    try:
        return git("describe", "--tags", "--abbrev=0").strip() or None
    except RuntimeError:
        return None


def _s(v):
    return None if v is None else (str(v).strip() or None)


def flatten(roots: list[dict]) -> list[dict]:
    """Nested nodes -> one record per node, parents before children."""
    out = []

    def walk(node, parent, path):
        name = _s(node.get("name")) or "?"
        path = [*path, name]
        rec = {"code": _s(node.get("code")), "name": name, "parent": parent, "level": len(path),
               "path": path, "full_path": " > ".join(path), "scope": _s(node.get("scope")),
               "sensitive": _s(node.get("sensitive")), "status": _s(node.get("status")) or "active",
               "replaced_by": _s(node.get("replaced_by")), "order": _order(node)}
        out.append(rec)
        for child in arrange(node.get("children") or [], _order, lambda c: _s(c.get("code"))):
            walk(child, rec["code"], path)

    for root in arrange(roots, _order, lambda c: _s(c.get("code"))):
        walk(root, None, [])
    return out


def code_key(code):
    return [int(p) if p.isdigit() else 10**6 for p in (code or "").split(".")]


def _order(node):
    v = node.get("order")
    return v if isinstance(v, int) and not isinstance(v, bool) else None


def arrange(items, get_order, get_code):
    """Display order of siblings: sorted by code, then each node with 'order: N' is put in place N
    (the others move down; a number past the end means last)."""
    out = sorted((i for i in items if get_order(i) is None), key=lambda i: code_key(get_code(i)))
    for i in sorted((i for i in items if get_order(i) is not None),
                    key=lambda i: (get_order(i), code_key(get_code(i)))):
        out.insert(min(get_order(i) - 1, len(out)), i)
    return out


# ---------------------------------------------------------------- changes
def diff(old: list[dict], new: list[dict]) -> list[dict]:
    o = {r["code"]: r for r in old}
    n = {r["code"]: r for r in new}
    changes = []

    def add(kind, r, field=None, before=None, after=None):
        changes.append({"change": kind, "code": r["code"], "path": r["full_path"],
                        "field": field, "old": before, "new": after})

    for code, r in n.items():
        b = o.get(code)
        if b is None:
            add("Added", r, after=r["name"])
            continue
        if b["status"] != r["status"]:
            if r["status"] == "retired":
                add("Retired", r, "status", "active", f"retired, replaced by {r['replaced_by'] or '?'}")
            else:
                add("Un-retired", r, "status", b["status"], r["status"])
        if b["name"] != r["name"]:
            add("Renamed", r, "name", b["name"], r["name"])
        for key, label in FIELDS:
            if key == "replaced_by" and b["status"] != r["status"]:
                continue                              # already part of Retired
            if b[key] != r[key]:
                add("Updated", r, label, b[key], r[key])
    for code, b in o.items():
        if code not in n:
            add("Deleted", b, before=b["name"])
    changes.sort(key=lambda c: (ORDER.index(c["change"]), code_key(c["code"])))
    return changes


def by_code(changes):
    out = {}
    for c in changes:
        out.setdefault(c["code"], []).append(c)
    return out


def summary(changes) -> str:
    counts = {k: sum(c["change"] == k for c in changes) for k in ORDER}
    return ", ".join(f"{v} {k.lower()}" for k, v in counts.items() if v) or "no changes"


def describe(c) -> str:
    if c["change"] == "Added":
        return "new node"
    if c["change"] == "Deleted":
        return "deleted (not allowed: retire instead)"
    return f"{c['field']}: {c['old'] or '(empty)'} → {c['new'] or '(empty)'}"


# ---------------------------------------------------------------- HTML
def nest(flat, changed):
    items = {}
    for r in flat:
        node = {"id": r["code"], "name": r["name"], "level": r["level"], "parent": r["parent"], "children": []}
        for k in ("scope", "replaced_by", "order"):  # the sensitive label is left out of the page
            if r[k]:
                node[k] = r[k]
        if r["status"] != "active":
            node["retired"] = True
        if r["code"] in changed:
            node["changes"] = [{"change": c["change"], "text": describe(c)} for c in changed[r["code"]]]
        items[r["code"]] = node
    roots = []
    for node in items.values():
        parent = items.get(node.pop("parent"))
        (parent["children"] if parent else roots).append(node)
    place = lambda lst: arrange(lst, lambda c: c.get("order"), lambda c: c["id"])
    for node in items.values():
        node["children"] = place(node["children"])
    return place(roots)


def write_html(flat, changes, meta, path: Path):
    template = TEMPLATE.read_text(encoding="utf-8")
    html = (template
            .replace("/*__DATA__*/null", json.dumps(nest(flat, by_code(changes)), ensure_ascii=False))
            .replace("/*__META__*/null", json.dumps(meta, ensure_ascii=False)))
    path.write_text(html, encoding="utf-8")


# ---------------------------------------------------------------- Excel
FILL = {"Added": "C6EFCE", "Renamed": "FFEB9C", "Updated": "FFEB9C", "Retired": "D9D9D9",
        "Deleted": "FFC7CE", "Un-retired": "FFC7CE"}


def write_excel(flat, changes, meta, path: Path):
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter

    bold = Font(bold=True)
    head_fill = PatternFill("solid", fgColor="1F3864")
    head_font = Font(bold=True, color="FFFFFF")
    fills = {k: PatternFill("solid", fgColor=v) for k, v in FILL.items()}

    def sheet(ws, columns, rows, widths, row_kind=None):
        ws.append(columns)
        for cell in ws[1]:
            cell.fill, cell.font = head_fill, head_font
            cell.alignment = Alignment(vertical="center")
        for i, row in enumerate(rows):
            ws.append(row)
            kind = row_kind(i) if row_kind else None
            if kind:                                   # colour the whole row
                for cell in ws[ws.max_row]:
                    cell.fill = fills[kind]
        for i, w in enumerate(widths, 1):
            ws.column_dimensions[get_column_letter(i)].width = w
        ws.freeze_panes = "B2"
        ws.auto_filter.ref = ws.dimensions

    base = meta["base"] or "-"
    changed = by_code(changes)
    depth = max(3, max(r["level"] for r in flat))
    level_names = ["L1 Category", "L2 Subcategory", "L3 Product Type"] + [f"L{i}" for i in range(4, depth + 1)]

    wb = Workbook()
    ws = wb.active
    ws.title = "Tree"
    rows, kinds = [], []
    for r in flat:                                  # display order (see flatten)
        cs = changed.get(r["code"], [])
        levels = r["path"] + [None] * (depth - len(r["path"]))
        rows.append([r["code"], *levels, r["full_path"], r["level"], r["order"], r["status"], r["replaced_by"],
                     r["sensitive"], r["scope"],
                     ", ".join(dict.fromkeys(c["change"] for c in cs)) or None,
                     "; ".join(describe(c) for c in cs) or None])
        kinds.append(min((c["change"] for c in cs), key=ORDER.index) if cs else None)
    sheet(ws, ["Node ID", *level_names, "Full Path", "Level", "Order", "Status", "Replaced By", "Sensitive",
               "Scope", f"Change since {base}", "What changed"],
          rows, [10, *[24] * depth, 60, 7, 7, 9, 12, 12, 40, 18, 50], lambda i: kinds[i])

    ws = wb.create_sheet("Changes")
    sheet(ws, ["Change", "Node ID", "Full Path", "Field", "Before", "After"],
          [[c["change"], c["code"], c["path"], c["field"], c["old"], c["new"]] for c in changes],
          [12, 10, 60, 14, 35, 35], lambda i: changes[i]["change"])
    if not changes:
        ws.append([f"No changes since {base}."])

    ws = wb.create_sheet("About")
    info = [("Version", meta["version"]), ("Branch", meta["branch"]), ("Compared with", base), ("Changes", meta["summary"]),
            ("Active nodes", sum(r["status"] == "active" for r in flat)),
            ("Retired nodes", sum(r["status"] != "active" for r in flat)),
            ("Generated", meta["generated"]), ("Source", meta["source"]), (None, None),
            ("Colours", None)] + [(k, None) for k in ORDER]
    for k, v in info:
        ws.append([k, v])
        if k in fills:
            ws.cell(ws.max_row, 1).fill = fills[k]
        elif k:
            ws.cell(ws.max_row, 1).font = bold
    ws.column_dimensions["A"].width = 16
    ws.column_dimensions["B"].width = 60
    wb.save(path)


# ---------------------------------------------------------------- main
def l1_of(code):
    return (code or "").split(".")[0]


def changed_elsewhere(only) -> list[str]:
    """YAML files outside `only` that this branch changes compared with main (committed or not)."""
    try:
        files = set(git("diff", "--name-only", "main...HEAD").splitlines())
        files |= set(git("diff", "--name-only", "HEAD").splitlines())
    except RuntimeError:                              # no main branch, no commits yet
        return []
    return sorted(f for f in files if re.fullmatch(r"\d{2}_[^/]*\.yaml", f) and f[:2] not in only)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--since", help="tag or commit to compare with (default: the latest version tag)")
    pick = ap.add_mutually_exclusive_group()
    pick.add_argument("--all", action="store_true", help="the whole tree, also on a review branch")
    pick.add_argument("--only", nargs="+", metavar="NN", help="only these L1 categories, e.g. --only 07 14")
    a = ap.parse_args(argv)
    sys.stdout.reconfigure(errors="replace")     # some consoles can't print →

    flat = flatten(load_working())
    base = a.since or latest_tag()
    changes = diff(flatten(load_at(base)), flat) if base else []
    try:
        branch = git("branch", "--show-current").strip() or "detached"
    except RuntimeError:
        branch = "no-git"

    # which categories: --only, else the one the branch is named after (07_..._review), else all
    l1s = {r["code"] for r in flat if r["level"] == 1}
    named = re.match(r"(\d{2})_", branch)
    only = [c.zfill(2) for c in a.only] if a.only else [named[1]] if named and named[1] in l1s and not a.all else []
    if unknown := [c for c in only if c not in l1s]:
        raise SystemExit(f"There is no L1 {', '.join(unknown)}")
    if only:
        flat = [r for r in flat if l1_of(r["code"]) in only]
        changes = [c for c in changes if l1_of(c["code"]) in only]
    version = (base or "v0").lstrip("v") + (" + changes" if changes or not base else "")
    meta = {"version": version, "base": base, "branch": branch, "summary": summary(changes),
            "source": "YAML files in version_control", "generated": dt.date.today().isoformat(),
            "deleted": [f"{c['code']} {c['path']}" for c in changes if c["change"] == "Deleted"]}

    OUT.mkdir(exist_ok=True)
    stem = "taxonomy_" + "".join(ch if ch.isalnum() or ch in "-_." else "_" for ch in branch)
    if a.only:                                        # own files, so the branch's usual ones are kept
        stem += "_only_" + "_".join(only)
    html, xlsx = OUT / f"{stem}.html", OUT / f"{stem}.xlsx"
    write_html(flat, changes, meta, html)
    try:
        write_excel(flat, changes, meta, xlsx)
    except PermissionError:
        raise SystemExit(f"{xlsx.name} is open in Excel - close it and run again")
    print(f"Version {version} ({len(flat)} nodes). Since {base or 'the start'}: {summary(changes)}")
    for c in changes:                                 # the full list is in the Excel's Changes sheet
        if c["change"] in ("Deleted", "Un-retired"):  # against the rules
            print(f"  {c['change']:<10} {c['code']:<10} {describe(c)}")
    print(f"Wrote {html.relative_to(ROOT)} and {xlsx.relative_to(ROOT)}"
          + (f" - only {', '.join(only)} (whole tree: --all)" if only else " - whole tree"))
    if only and (other := changed_elsewhere(only)):
        print(f"Note: this branch also changes {', '.join(other)} - not in these files")


if __name__ == "__main__":
    main()
