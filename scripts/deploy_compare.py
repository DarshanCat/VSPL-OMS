"""Compare the backend source running in production with the local backend, for safe_deploy.ps1.

usage: python deploy_compare.py <prod_backend_dir> <local_backend_dir> <file> [<file> ...]

Prints, for the files being deployed, whether each is new or changed against production (with the number of
lines added/removed), then lists local files that differ from production but are NOT being deployed (a stale
local tree: those are left exactly as production has them). Exit code 2 if a listed file is missing locally.
Line endings are ignored.
"""
import difflib
import os
import sys

SKIP_DIRS = {"__pycache__", ".pytest_cache", "data", "node_modules", ".venv"}
SKIP_EXT = (".pyc", ".db", ".xlsx", ".xls")


def read(path):
    with open(path, "rb") as f:
        return f.read().replace(b"\r\n", b"\n")


def tree(root):
    out = {}
    for d, ds, fs in os.walk(root):
        ds[:] = [x for x in ds if x not in SKIP_DIRS]
        for f in fs:
            if f.endswith(SKIP_EXT):
                continue
            p = os.path.join(d, f)
            out[os.path.relpath(p, root).replace("\\", "/")] = p
    return out


def main():
    prod_root, local_root, files = sys.argv[1], sys.argv[2], [f.replace("\\", "/") for f in sys.argv[3:]]
    prod, local = tree(prod_root), tree(local_root)
    bad = False
    print("Files to deploy (compared with what is in production):")
    for f in files:
        if f not in local:
            print(f"  MISSING LOCALLY  {f}")
            bad = True
        elif f not in prod:
            print(f"  NEW              {f}")
        elif read(prod[f]) == read(local[f]):
            print(f"  UNCHANGED        {f}  (nothing to deploy)")
        else:
            a = read(prod[f]).decode("utf-8", "replace").splitlines()
            b = read(local[f]).decode("utf-8", "replace").splitlines()
            add = rem = 0
            for line in difflib.unified_diff(a, b, lineterm="", n=0):
                if line.startswith("+") and not line.startswith("+++"):
                    add += 1
                elif line.startswith("-") and not line.startswith("---"):
                    rem += 1
            print(f"  CHANGED          {f}  (+{add} / -{rem} lines)")
    listed = set(files)
    stale = sorted(f for f in set(prod) | set(local) if f not in listed and (f not in prod or f not in local or read(prod[f]) != read(local[f])))
    if stale:
        print("\nDiffer from production but are NOT being deployed (left as production has them):")
        for f in stale:
            print("  " + ("only in production" if f not in local else "only local" if f not in prod else "differs") + "  " + f)
    sys.exit(2 if bad else 0)


main()
