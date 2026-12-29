import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CONFIG_PATH = ROOT / "release-please-config.json"
MANIFEST_PATH = ROOT / ".release-please-manifest.json"
PYPROJECT_PATH = ROOT / "pyproject.toml"
WORKFLOW_PATH = ROOT / ".github" / "workflows" / "release-please.yml"
LEGACY_WORKFLOW_PATH = ROOT / ".github" / "workflows" / "release.yml"


def _read_pyproject_version() -> str:
    text = PYPROJECT_PATH.read_text(encoding="utf-8")
    try:
        import tomllib
    except ModuleNotFoundError:
        in_project = False
        for raw_line in text.splitlines():
            line = raw_line.strip()
            if line.startswith("["):
                in_project = line == "[project]"
                continue
            if in_project:
                match = re.match(r'^version\s*=\s*"([^"]+)"', line)
                if match:
                    return match.group(1)
        raise AssertionError("Could not find [project].version in pyproject.toml")
    return tomllib.loads(text)["project"]["version"]


def test_release_please_config_structure():
    config = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
    assert config["$schema"] == (
        "https://raw.githubusercontent.com/googleapis/release-please/main/schemas/config.json"
    )
    assert isinstance(config.get("packages"), dict)
    assert "." in config["packages"]

    root_pkg = config["packages"]["."]
    assert root_pkg["release-type"] == "python"
    assert root_pkg["package-name"] == "divvyau"
    assert root_pkg["include-component-in-tag"] is False
    assert root_pkg["bump-minor-pre-major"] is True
    assert root_pkg["bump-patch-for-minor-pre-major"] is True
    assert root_pkg["changelog-path"] == "CHANGELOG.md"


def test_release_please_manifest_matches_pyproject_version():
    manifest = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
    assert isinstance(manifest, dict)
    assert "." in manifest
    assert manifest["."] == _read_pyproject_version()


def test_release_please_workflow_configuration():
    assert WORKFLOW_PATH.is_file()
    assert not LEGACY_WORKFLOW_PATH.exists()

    workflow = WORKFLOW_PATH.read_text(encoding="utf-8")
    assert "permissions: {}" in workflow
    assert "googleapis/release-please-action@" in workflow
    assert "config-file: release-please-config.json" in workflow
    assert "manifest-file: .release-please-manifest.json" in workflow
    assert "needs.release-please.outputs.release_created == 'true'" in workflow
    assert "python -m build" in workflow
    assert "gh release upload" in workflow
