from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CONFIG_PATH = ROOT / "release-please-config.json"
MANIFEST_PATH = ROOT / ".release-please-manifest.json"
WORKFLOW_PATH = ROOT / ".github" / "workflows" / "release-please.yml"
NIGHTLY_WORKFLOW_PATH = ROOT / ".github" / "workflows" / "nightly.yml"
LEGACY_WORKFLOW_PATH = ROOT / ".github" / "workflows" / "release.yml"
CALVER_SCRIPT_PATH = ROOT / "scripts" / "calver.py"


def test_legacy_release_files_removed():
    assert not CONFIG_PATH.exists()
    assert not MANIFEST_PATH.exists()
    assert not LEGACY_WORKFLOW_PATH.exists()
    assert CALVER_SCRIPT_PATH.is_file()


def test_release_please_workflow_manual_calver_configuration():
    assert WORKFLOW_PATH.is_file()
    workflow = WORKFLOW_PATH.read_text(encoding="utf-8")

    assert "permissions: {}" in workflow
    assert "workflow_dispatch:" in workflow
    assert "version:" in workflow
    assert "branches: [main]" in workflow
    assert (
        "github.event_name == 'workflow_dispatch' || "
        "startsWith(github.event.head_commit.message, 'chore(main): release ')"
    ) in workflow

    assert (
        "googleapis/release-please-action@27f1e904f8f8f51ba798e71484ab92895a74d0dc"
        in workflow
    )
    assert "release-type: python" in workflow
    assert "release-as: ${{ steps.calver.outputs.version }}" in workflow
    assert "skip-github-pull-request: true" in workflow
    assert "config-file:" not in workflow
    assert "manifest-file:" not in workflow
    assert "scripts/calver.py" in workflow
    assert "next-stable" in workflow

    assert "needs.release-please.outputs.release_created == 'true'" in workflow
    assert "ruff check ." in workflow
    assert "python tests/test_cgt.py" in workflow
    assert "python -m pytest" in workflow
    assert "python -m build" in workflow
    assert "SHA256SUMS.txt" in workflow
    assert "actions/upload-artifact@v7" in workflow
    assert "gh release upload" in workflow


def test_nightly_workflow_configuration():
    assert NIGHTLY_WORKFLOW_PATH.is_file()
    workflow = NIGHTLY_WORKFLOW_PATH.read_text(encoding="utf-8")

    assert "permissions: {}" in workflow
    assert "schedule:" in workflow
    assert "cron: '0 16 * * *'" in workflow
    assert "workflow_dispatch:" in workflow
    assert "force:" in workflow
    assert "type: boolean" in workflow
    assert "group: nightly-prerelease" in workflow
    assert "cancel-in-progress: false" in workflow

    # Skip-if-unchanged check
    assert "git tag -l 'nightly-*' --sort=-creatordate | head -n 1" in workflow
    assert 'git rev-list -n 1 "$last_tag"' in workflow
    assert 'if [ "$last_sha" = "$GITHUB_SHA" ]; then' in workflow
    assert "$GITHUB_STEP_SUMMARY" in workflow

    # Lint and tests must run before publishing the prerelease
    lint_idx = workflow.index("ruff check .")
    cgt_idx = workflow.index("python tests/test_cgt.py")
    pytest_idx = workflow.index("python -m pytest")
    node_idx = workflow.index("node --check divvy_ui/static/app.js")
    publish_idx = workflow.index("gh release create")
    assert lint_idx < publish_idx
    assert cgt_idx < publish_idx
    assert pytest_idx < publish_idx
    assert node_idx < publish_idx

    # CalVer nightly calculation, local pyproject patch, build, checksums, upload
    assert "scripts/calver.py" in workflow
    assert "next-nightly" in workflow
    assert "patch-pyproject" in workflow
    assert "python -m build" in workflow
    assert "SHA256SUMS.txt" in workflow
    assert "actions/upload-artifact@v7" in workflow

    # Prerelease publishing flags
    assert "--prerelease" in workflow
    assert "--latest=false" in workflow
    assert "--generate-notes" in workflow

    # Retention cleanup keeps newest 14 nightly-* prereleases and guards tag prefix
    assert "nightlies[14:]" in workflow
    assert 'startswith("nightly-")' in workflow
    assert "gh" in workflow and "--cleanup-tag" in workflow
