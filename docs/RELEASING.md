# Releasing to PyPI

The package is on PyPI since 0.3.0 (16 December 2026): https://pypi.org/project/ai-use-audit/. The workflow `.github/workflows/publish.yml` publishes each release. It uses PyPI trusted publishing, so no long-lived PyPI password or token is stored anywhere.

## One-time set-up, by the owner

This set-up is done. It is kept here as a record.

1. On GitHub, open the repository settings, then Environments, and create an environment called `pypi`. Add yourself as a required reviewer, so no release is published without your click. GitHub lets repository administrators bypass this rule unless "Allow administrators to bypass configured protection rules" is switched off. Do this first: the PyPI step below trusts whatever runs in that environment.
2. On PyPI, sign in and open "Publishing". Add a pending trusted publisher with these values:
   - PyPI project name: `ai-use-audit`
   - Owner: `homayoun-safarpour`
   - Repository name: `ai-use-audit`
   - Workflow name: `publish.yml`
   - Environment name: `pypi`

## Each release

1. Change the version in `pyproject.toml` and `src/aiuseaudit/__init__.py`, and merge the change to the default branch. `tests/test_release_version.py` fails when they differ.
2. On GitHub, make a release whose tag is `v` plus that version, for example `v0.3.0`.
3. The workflow refuses to build when the tag and the version differ, or when the tagged commit is not on the default branch. It builds the package, installs the built wheel, runs the README's first command (it must exit 2 with an overall FAIL), runs the tests with the policy extra and no skip allowed, and prints SHA-256 checksums. It then waits for your approval of the `pypi` environment. After you approve, it publishes to PyPI.

A pre-release uploads nothing.
