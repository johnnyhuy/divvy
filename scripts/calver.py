"""CalVer version calculation and pyproject.toml patching helpers.

Pure standard-library module used by manual CalVer release and nightly
prerelease workflows.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from collections.abc import Iterable, Sequence
from datetime import date, datetime, timezone
from pathlib import Path

try:
    import tomllib
except ModuleNotFoundError:  # pragma: no cover - Python 3.10 fallback
    tomllib = None

ISO_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
CALVER_RE = re.compile(r"^[1-9]\d{3}\.([1-9]|1[0-2])\.(0|[1-9]\d*)$")
STABLE_TAG_RE = re.compile(r"^v([1-9]\d{3})\.([1-9]|1[0-2])\.(0|[1-9]\d*)$")
PEP440_VERSION_RE = re.compile(
    r"^(?:\d+!)?\d+(?:\.\d+)*(?:(?:a|b|rc)\d+)?(?:\.post\d+)?(?:\.dev\d+)?$"
)
VERSION_LINE_RE = re.compile(
    r'^(\s*version\s*=\s*)(["\'])([^"\']*)(\2)(\s*(?:#.*)?)$'
)


def parse_iso_date(value: str | None) -> date:
    """Parse a strict YYYY-MM-DD date string, defaulting to today in UTC."""
    if value is None:
        return datetime.now(timezone.utc).date()
    if not ISO_DATE_RE.fullmatch(value):
        raise ValueError(f"Invalid ISO date {value!r}; expected YYYY-MM-DD")
    return date.fromisoformat(value)


def validate_stable_version(version: str) -> str:
    """Validate non-zero-padded PEP 440 + SemVer CalVer (YYYY.M.PATCH)."""
    if not CALVER_RE.fullmatch(version):
        raise ValueError(
            f"Invalid CalVer version {version!r}; expected non-zero-padded "
            "YYYY.M.PATCH (e.g. 2026.1.0)"
        )
    return version


def next_stable(
    release_date: date | str | None = None,
    *,
    tags: Iterable[str] = (),
    override: str | None = None,
) -> str:
    """Compute the next stable CalVer version for the given date and tags."""
    if override is not None and override != "":
        return validate_stable_version(override)

    target_date = (
        release_date
        if isinstance(release_date, date)
        else parse_iso_date(release_date)
    )
    max_patch: int | None = None
    for raw_tag in tags:
        match = STABLE_TAG_RE.fullmatch(raw_tag.strip())
        if not match:
            continue
        year = int(match.group(1))
        month = int(match.group(2))
        patch = int(match.group(3))
        if year == target_date.year and month == target_date.month and (
            max_patch is None or patch > max_patch
        ):
            max_patch = patch

    next_patch = 0 if max_patch is None else max_patch + 1
    return f"{target_date.year}.{target_date.month}.{next_patch}"


def next_nightly(
    release_date: date | str | None = None,
    *,
    run_number: int,
    tags: Iterable[str] = (),
) -> tuple[str, str]:
    """Compute the nightly GitHub tag and PEP 440 dev version."""
    if isinstance(run_number, bool) or not isinstance(run_number, int) or run_number < 1:
        raise ValueError(
            f"Invalid run number {run_number!r}; expected a positive integer"
        )

    target_date = (
        release_date
        if isinstance(release_date, date)
        else parse_iso_date(release_date)
    )
    base_tag = (
        f"nightly-{target_date.year:04d}.{target_date.month:02d}."
        f"{target_date.day:02d}"
    )
    same_day_re = re.compile(rf"^{re.escape(base_tag)}(?:-([1-9]\d*))?$")

    max_suffix = 0
    for raw_tag in tags:
        match = same_day_re.fullmatch(raw_tag.strip())
        if not match:
            continue
        suffix = 1 if match.group(1) is None else int(match.group(1))
        max_suffix = max(max_suffix, suffix)

    tag = base_tag if max_suffix == 0 else f"{base_tag}-{max_suffix + 1}"
    version = f"{target_date.year}.{target_date.month}.{target_date.day}.dev{run_number}"
    return tag, version


def patch_pyproject(version: str, path: Path | str = Path("pyproject.toml")) -> str:
    """Update only `[project].version` inside a pyproject.toml file."""
    if not PEP440_VERSION_RE.fullmatch(version):
        raise ValueError(f"Invalid PEP 440 version {version!r}")

    pyproject_path = Path(path)
    original = pyproject_path.read_text(encoding="utf-8")

    in_project = False
    matches = 0
    updated_lines: list[str] = []

    for raw_line in original.splitlines(keepends=True):
        if raw_line.endswith("\r\n"):
            body, eol = raw_line[:-2], "\r\n"
        elif raw_line.endswith("\n"):
            body, eol = raw_line[:-1], "\n"
        else:
            body, eol = raw_line, ""

        stripped = body.strip()
        if stripped.startswith("["):
            header = stripped.split("#", 1)[0].strip()
            in_project = header == "[project]"
            updated_lines.append(raw_line)
            continue

        if in_project:
            match = VERSION_LINE_RE.fullmatch(body)
            if match:
                matches += 1
                updated_lines.append(
                    f'{match.group(1)}"{version}"{match.group(5)}{eol}'
                )
                continue

        updated_lines.append(raw_line)

    if matches != 1:
        raise ValueError(
            f"Expected exactly 1 [project].version entry in {pyproject_path}, "
            f"found {matches}"
        )

    updated = "".join(updated_lines)
    if tomllib is not None:
        parsed = tomllib.loads(updated)
        if parsed.get("project", {}).get("version") != version:
            raise ValueError(
                f"Patched [project].version in {pyproject_path} did not parse as "
                f"{version!r}"
            )

    pyproject_path.write_text(updated, encoding="utf-8")
    return version


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Compute CalVer releases, nightly prereleases, and patch pyproject.toml."
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    stable_parser = subparsers.add_parser(
        "next-stable",
        help="Compute the next non-zero-padded YYYY.M.PATCH stable CalVer version.",
    )
    stable_parser.add_argument(
        "--date",
        default=None,
        help="Release date in YYYY-MM-DD (defaults to today in UTC).",
    )
    stable_parser.add_argument(
        "--override",
        default=None,
        help="Explicit CalVer override (must match non-zero-padded YYYY.M.PATCH).",
    )
    stable_parser.add_argument(
        "--tags",
        nargs="*",
        default=[],
        help="Existing git tags to consider.",
    )
    stable_parser.add_argument(
        "--format",
        choices=("text", "json", "github"),
        default="text",
        help="Output format (default: text).",
    )

    nightly_parser = subparsers.add_parser(
        "next-nightly",
        help="Compute the nightly GitHub tag and PEP 440 dev version.",
    )
    nightly_parser.add_argument(
        "--date",
        default=None,
        help="Build date in YYYY-MM-DD (defaults to today in UTC).",
    )
    nightly_parser.add_argument(
        "--run-number",
        type=int,
        required=True,
        help="Monotonic CI run number (>= 1) for the .dev<N> suffix.",
    )
    nightly_parser.add_argument(
        "--tags",
        nargs="*",
        default=[],
        help="Existing nightly git tags to check for same-day collisions.",
    )
    nightly_parser.add_argument(
        "--format",
        choices=("text", "json", "github"),
        default="text",
        help="Output format (default: text).",
    )

    patch_parser = subparsers.add_parser(
        "patch-pyproject",
        help="Update [project].version in pyproject.toml.",
    )
    patch_parser.add_argument(
        "--version",
        required=True,
        help="PEP 440 version string to write into [project].version.",
    )
    patch_parser.add_argument(
        "--path",
        type=Path,
        default=Path("pyproject.toml"),
        help="Path to pyproject.toml (default: pyproject.toml).",
    )

    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)

    try:
        if args.command == "next-stable":
            version = next_stable(
                args.date,
                tags=args.tags,
                override=args.override,
            )
            tag = f"v{version}"
            if args.format == "github":
                print(f"tag={tag}")
                print(f"version={version}")
            elif args.format == "json":
                print(json.dumps({"tag": tag, "version": version}))
            else:
                print(version)
            return 0

        if args.command == "next-nightly":
            tag, version = next_nightly(
                args.date,
                run_number=args.run_number,
                tags=args.tags,
            )
            if args.format == "github":
                print(f"tag={tag}")
                print(f"version={version}")
            elif args.format == "json":
                print(json.dumps({"tag": tag, "version": version}))
            else:
                print(f"{tag} {version}")
            return 0

        if args.command == "patch-pyproject":
            patch_pyproject(args.version, args.path)
            return 0
    except (ValueError, OSError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2

    parser.error(f"Unknown command: {args.command}")
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
