import pytest
from extract_changelog import extract_section

CHANGELOG = """# Changelog

## [Unreleased]

### Added

- Tooling.

## [0.1.0] - 2026-12-25

### Added

- Calculator.
"""


def test_extract_section_returns_matching_version_body():
    text = extract_section(CHANGELOG, "0.1.0")
    assert "Calculator." in text
    assert "Tooling." not in text


def test_extract_section_rejects_missing_version():
    with pytest.raises(ValueError, match="no section"):
        extract_section(CHANGELOG, "9.9.9")
