import json
from pathlib import Path

import calver
import pytest


class TestNextStable:
    def test_first_release_of_month_starts_at_patch_zero(self):
        assert calver.next_stable("2026-12-29", tags=[]) == "2026.12.0"

    def test_month_rollover_resets_patch_and_omits_leading_zero(self):
        tags = ["v2026.12.0", "v2026.12.1", "v2026.12.9"]
        assert calver.next_stable("2027-01-02", tags=tags) == "2027.1.0"

    def test_same_month_bumps_max_patch(self):
        tags = ["v2026.12.0", "v2026.12.3", "v2026.12.1", "v2026.11.9"]
        assert calver.next_stable("2026-12-29", tags=tags) == "2026.12.4"

    def test_ignores_nightly_and_non_matching_tags(self):
        tags = [
            "nightly-2026.01.05",
            "nightly-2026.01.05-2",
            "v0.1.0",
            "v2026.01.0",
            "v2026.1.4-rc1",
            "2026.1.9",
            "release-2026.1.5",
        ]
        assert calver.next_stable("2026-01-05", tags=tags) == "2026.1.0"

    def test_accepts_valid_non_zero_padded_override(self):
        assert calver.next_stable("2026-12-29", override="2026.1.0") == "2026.1.0"
        assert calver.next_stable("2026-12-29", override="2026.12.15") == "2026.12.15"

    @pytest.mark.parametrize(
        "bad_version",
        [
            "2026.01.0",
            "2026.1.01",
            "2026.1.00",
            "2026.0.0",
            "2026.13.0",
            "v2026.1.0",
            "2026.1",
            "2026.1.0.dev1",
            "0.1.0",
        ],
    )
    def test_rejects_invalid_or_zero_padded_override(self, bad_version):
        with pytest.raises(ValueError, match="Invalid CalVer version"):
            calver.next_stable("2026-12-29", override=bad_version)

    def test_cli_next_stable_outputs_formats(self, capsys):
        rc = calver.main(
            [
                "next-stable",
                "--date",
                "2026-12-29",
                "--tags",
                "v2026.12.0",
                "nightly-2026.12.29",
            ]
        )
        assert rc == 0
        assert capsys.readouterr().out.strip() == "2026.12.1"

        rc = calver.main(
            [
                "next-stable",
                "--date",
                "2027-01-05",
                "--format",
                "github",
                "--tags",
            ]
        )
        assert rc == 0
        assert capsys.readouterr().out.splitlines() == [
            "tag=v2027.1.0",
            "version=2027.1.0",
        ]

    def test_cli_next_stable_rejects_zero_padded_override(self, capsys):
        rc = calver.main(
            ["next-stable", "--date", "2026-01-05", "--override", "2026.01.0"]
        )
        assert rc == 2
        assert "Invalid CalVer version" in capsys.readouterr().err


class TestNextNightly:
    def test_single_digit_month_and_day_formatting(self):
        tag, version = calver.next_nightly("2026-01-05", run_number=7, tags=[])
        assert tag == "nightly-2026.01.05"
        assert version == "2026.1.5.dev7"

    def test_same_day_collision_adds_numeric_suffix(self):
        tag2, ver2 = calver.next_nightly(
            "2026-01-05",
            run_number=8,
            tags=["nightly-2026.01.04", "nightly-2026.01.05", "v2026.1.0"],
        )
        assert tag2 == "nightly-2026.01.05-2"
        assert ver2 == "2026.1.5.dev8"

        tag3, ver3 = calver.next_nightly(
            "2026-01-05",
            run_number=9,
            tags=["nightly-2026.01.05", "nightly-2026.01.05-2"],
        )
        assert tag3 == "nightly-2026.01.05-3"
        assert ver3 == "2026.1.5.dev9"

    def test_rejects_non_positive_run_number(self):
        with pytest.raises(ValueError, match="Invalid run number"):
            calver.next_nightly("2026-01-05", run_number=0)
        with pytest.raises(ValueError, match="Invalid run number"):
            calver.next_nightly("2026-01-05", run_number=-3)

    def test_cli_next_nightly_github_json_and_text(self, capsys):
        rc = calver.main(
            [
                "next-nightly",
                "--date",
                "2026-01-05",
                "--run-number",
                "7",
                "--format",
                "github",
                "--tags",
            ]
        )
        assert rc == 0
        assert capsys.readouterr().out.splitlines() == [
            "tag=nightly-2026.01.05",
            "version=2026.1.5.dev7",
        ]

        rc = calver.main(
            [
                "next-nightly",
                "--date",
                "2026-01-05",
                "--run-number",
                "12",
                "--format",
                "json",
                "--tags",
                "nightly-2026.01.05",
            ]
        )
        assert rc == 0
        payload = json.loads(capsys.readouterr().out)
        assert payload == {
            "tag": "nightly-2026.01.05-2",
            "version": "2026.1.5.dev12",
        }

        rc = calver.main(
            [
                "next-nightly",
                "--date",
                "2026-12-29",
                "--run-number",
                "3",
                "--format",
                "text",
            ]
        )
        assert rc == 0
        assert capsys.readouterr().out.strip() == "nightly-2026.12.29 2026.12.29.dev3"


class TestPatchPyproject:
    def test_updates_only_project_version_preserving_other_sections(
        self, tmp_path: Path
    ):
        pyproject = tmp_path / "pyproject.toml"
        pyproject.write_text(
            '[build-system]\n'
            'requires = ["setuptools>=61"]\n'
            '\n'
            '[project]\n'
            'name = "divvyau"\n'
            'version = "0.1.0"  # keep comment\n'
            'description = "Example"\n'
            '\n'
            '[tool.custom]\n'
            'version = "9.9.9"\n',
            encoding="utf-8",
        )

        rc = calver.main(
            [
                "patch-pyproject",
                "--version",
                "2026.1.5.dev7",
                "--path",
                str(pyproject),
            ]
        )
        assert rc == 0

        updated = pyproject.read_text(encoding="utf-8")
        assert 'version = "2026.1.5.dev7"  # keep comment\n' in updated
        assert '[tool.custom]\nversion = "9.9.9"\n' in updated

    def test_rejects_missing_project_version(self, tmp_path: Path):
        pyproject = tmp_path / "pyproject.toml"
        pyproject.write_text(
            '[project]\nname = "divvyau"\n\n[tool.custom]\nversion = "1.0.0"\n',
            encoding="utf-8",
        )
        with pytest.raises(ValueError, match="Expected exactly 1"):
            calver.patch_pyproject("2026.12.0", pyproject)

    def test_rejects_invalid_version(self, tmp_path: Path):
        pyproject = tmp_path / "pyproject.toml"
        pyproject.write_text('[project]\nversion = "0.1.0"\n', encoding="utf-8")
        with pytest.raises(ValueError, match="Invalid PEP 440 version"):
            calver.patch_pyproject('bad"version', pyproject)
