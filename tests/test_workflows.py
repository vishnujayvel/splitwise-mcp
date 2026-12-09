"""
CI hardening checks on the GitHub Actions workflows: the default token is
read-only, jobs grant nothing beyond OIDC, checkouts don't leave credentials
on disk, and the artifact upload and download actions come from the same
generation.
"""

import re
from pathlib import Path

import pytest
import yaml

WORKFLOWS = Path(__file__).resolve().parent.parent / ".github" / "workflows"
WORKFLOW_FILES = sorted(WORKFLOWS.glob("*.yml"))
ALLOWED_JOB_PERMISSIONS = {("id-token", "write"), ("contents", "read")}


def _load(path: Path) -> dict:
    return yaml.safe_load(path.read_text())


def _steps(workflow: dict):
    for job in workflow["jobs"].values():
        yield from job.get("steps", [])


def _majors(workflow: dict, action: str) -> set[int]:
    pattern = re.compile(rf"actions/{action}@v(\d+)$")
    return {
        int(m.group(1))
        for step in _steps(workflow)
        if (m := pattern.match(step.get("uses", "")))
    }


def test_workflows_exist():
    assert {p.name for p in WORKFLOW_FILES} >= {"ci.yml", "publish.yml"}


@pytest.mark.parametrize("path", WORKFLOW_FILES, ids=lambda p: p.name)
def test_default_token_is_read_only(path):
    assert _load(path).get("permissions") == {"contents": "read"}


@pytest.mark.parametrize("path", WORKFLOW_FILES, ids=lambda p: p.name)
def test_jobs_grant_no_write_beyond_oidc(path):
    for name, job in _load(path)["jobs"].items():
        granted = set((job.get("permissions") or {}).items())
        assert granted <= ALLOWED_JOB_PERMISSIONS, f"{path.name} job {name}: {granted}"


@pytest.mark.parametrize("path", WORKFLOW_FILES, ids=lambda p: p.name)
def test_checkout_does_not_persist_credentials(path):
    checkouts = [
        step for step in _steps(_load(path))
        if step.get("uses", "").startswith("actions/checkout@")
    ]
    assert checkouts
    for step in checkouts:
        assert (step.get("with") or {}).get("persist-credentials") is False


def test_artifact_upload_and_download_match():
    workflow = _load(WORKFLOWS / "publish.yml")
    upload, download = _majors(workflow, "upload-artifact"), _majors(workflow, "download-artifact")
    assert len(upload) == 1 and len(download) == 1
    assert upload.pop() >= 7 and download.pop() >= 8
