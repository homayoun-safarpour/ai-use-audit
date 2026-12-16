"""The version is written in two files, and the publish workflow checks before it uploads."""

import tomllib
from pathlib import Path

import aiuseaudit

ROOT = Path(__file__).resolve().parents[1]
PYPROJECT = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))


def test_package_version_matches_pyproject():
    assert aiuseaudit.__version__ == PYPROJECT["project"]["version"]


def test_the_three_gates_are_dependencies_and_the_policy_engine_is_optional():
    deps = " ".join(PYPROJECT["project"]["dependencies"])
    for name in ("agent-trace-gate", "homi-gate", "judge-reliability-kit"):
        assert name in deps
    assert "agent-governance-toolkit" not in deps
    assert any("<4" in d for d in PYPROJECT["project"]["optional-dependencies"]["policy"])


def test_publish_workflow_checks_before_it_uploads():
    text = (ROOT / ".github" / "workflows" / "publish.yml").read_text(encoding="utf-8")
    lines = [ln.strip() for ln in text.splitlines()]
    upload_at = next(i for i, ln in enumerate(lines) if "upload-artifact@" in ln)
    for needed in (
        'test "$TAG" = "v$version"',
        'test "$code" -eq 2',
        "python -m pytest -q",
    ):
        assert needed in lines[:upload_at], needed
    assert "url: https://pypi.org/p/ai-use-audit" in lines
    assert "workflow_dispatch" not in text


def test_readme_gives_the_pypi_install_line():
    text = (ROOT / "README.md").read_text(encoding="utf-8")
    assert "`python -m pip install ai-use-audit`" in text
