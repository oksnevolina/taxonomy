# BIS Product Taxonomy

One YAML file per L1 category. Git keeps the history; each version is a tag (`v1.1`, `v1.2`, …).

## The rules
1. **IDs are permanent.** Never change a `code`. Only `name` may be reworded.
2. **Add, do not move.** New detail goes in as a new node under an existing one.
3. **Retire, do not delete.** Add `status: retired` and `replaced_by: "<code>"` to a node that's no longer used.
4. **Every change has a version.** Tag the commit (`v1.2`) when a set of changes is ready.

## Code for a new node
```powershell
py tools/next_code.py 05.01
```
This answers `05.01.08`: the next free code under 05.01. Leave out the parent for a new L1.
Retired codes and codes from earlier versions are never reused. Keep codes in quotes in the YAML: `code: "05.01.08"`.

**Display order.** Nodes show sorted by code. To show one in another place among its siblings, add `order: 3`
(shown 3rd; the others move down one). Retired siblings count as places too. Only that node needs a number.
Only the display changes, never the code.

## Check your changes
```powershell
py tools/validate.py
```
Checks the YAML and the rules: code format, each code fits its parent, no duplicate codes, retired nodes have a
valid `replaced_by`, no unknown fields, and nothing from the latest version tag was deleted, recoded or un-retired.
Errors must be fixed; warnings are advisory.

**Automatically before every commit** (once per computer):
```powershell
py tools/validate.py --install-hook
```
After this, a commit with errors is stopped, in PyCharm and in PowerShell alike, and the errors are shown.

**Live in PyCharm while you type** (once per computer): Settings → Languages & Frameworks → Schemas and DTDs →
JSON Schema Mappings → **+**. Name: `Taxonomy`. Schema file: `tools/node.schema.json`. Schema version:
JSON Schema version 7. Then **+** under the mappings, choose **File path pattern**, and type `*.yaml`.
PyCharm then underlines typos in field names, codes without quotes, wrong code formats, and retired nodes
without `replaced_by`, and suggests field names as you type.

## See the tree and what changed
Once:
```powershell
py -m pip install -r requirements.txt
```
Then, whenever you want to see the tree:
```powershell
py tools/build.py
```
On `main` you get the whole tree. On a review branch you get only its category, taken from the branch name
(`07_health_pharma_review` → 07). For the whole tree on a branch add `--all`; to pick categories: `--only 07 14`
(saved separately, as `taxonomy_<branch>_only_07_14`).

This writes two files to `output\` (Git ignores this folder):
- `taxonomy_<branch>.html` is a clickable tree. Open it in a browser. Tick **Only changes** to see just what changed.
- `taxonomy_<branch>.xlsx` has the same tree, a **Changes** sheet and an **About** sheet. Changed rows are coloured.

Changes are counted since the latest version tag. To compare with another version: `py tools/build.py --since v1.1`.

## Share one category in Slack
```powershell
py tools/slack.py 07
```
Copies category 07 as Slack text to the clipboard (and saves it as `output\slack_07_<branch>.txt`). Paste it into
Slack. L2s are bold, new nodes get :new:, renames :pencil2: with the old name, retired nodes are struck through.
Add `--changes` to show only the changed nodes and their parents.
