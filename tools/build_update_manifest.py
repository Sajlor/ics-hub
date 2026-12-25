"""Generate the update manifest for a reviewed, exact public source commit."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import re

from build_standalone import FILES, ROOT

SYSTEM_FILES = ("requirements.txt", "ics-hub.service", "launcher.py", "install.sh")


def compatibility(root):
    # Same ordered GNU sha256sum format as install.sh.
    lines = "".join(f"{sha256((root / p).read_bytes()).hexdigest()}  {p}\n" for p in SYSTEM_FILES)
    return sha256(lines.encode()).hexdigest()


def manifest(root, revision):
    if not re.fullmatch(r"[a-f0-9]{40}", revision):
        raise ValueError("Supply the exact public source commit SHA")
    m = re.search(r'^__version__\s*=\s*["\'](\d+\.\d+\.\d+)["\']',
                  (root / "icshub/__init__.py").read_text(), re.M)
    return {"version": m[1], "revision": revision, "compatibility": compatibility(root),
            "files": {p: sha256((root / p).read_bytes()).hexdigest()
                      for p in FILES if p.startswith("icshub/")}}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source-commit", required=True)
    parser.add_argument("--output", type=Path, default=ROOT / "releases/latest.json")
    args = parser.parse_args()
    args.output.parent.mkdir(exist_ok=True, parents=True)
    args.output.write_text(json.dumps(manifest(ROOT, args.source_commit), indent=2, sort_keys=True) + "\n")
    print(args.output)


if __name__ == "__main__":
    main()
