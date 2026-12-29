"""Extract one version section from CHANGELOG.md for release notes."""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

HEADING = re.compile(r"^## \[([^\]]+)\]")


def extract_section(changelog: str, version: str) -> str:
    lines = changelog.splitlines()
    start = None
    for index, line in enumerate(lines):
        match = HEADING.match(line)
        if match and match.group(1) == version:
            start = index + 1
            break
    if start is None:
        raise ValueError(f"CHANGELOG.md has no section for version {version}")

    body: list[str] = []
    for line in lines[start:]:
        if HEADING.match(line):
            break
        body.append(line)
    text = "\n".join(body).strip()
    if not text:
        raise ValueError(f"CHANGELOG.md section for {version} is empty")
    return text + "\n"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("version", help="Version heading to extract, e.g. 0.1.0")
    parser.add_argument(
        "--changelog",
        default="CHANGELOG.md",
        help="Path to the changelog file",
    )
    args = parser.parse_args()
    try:
        sys.stdout.write(extract_section(Path(args.changelog).read_text(), args.version))
    except (OSError, ValueError) as exc:
        print(exc, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
