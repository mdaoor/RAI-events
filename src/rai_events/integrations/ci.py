"""ai-handover in CI: every handover version as events (events.md 3.1 to 3.3).

The GitHub Action in ``integrations/github-action`` runs this on each push that changes a handover file:

    rai-events handover events credit.handover.yaml --old-git origin/main --version "$GITHUB_SHA" --gates G1,G2

It reads the file as it is now and as it was at the git ref, sends the section, row and gate events of the change
(see :mod:`rai_events.handover.events`), and takes the CI run's link and author from the CI's own variables.
Gate results need ai-handover installed (its rules are not part of this package); without it, pass ``--no-gates``
or the job fails with a clear message.
"""
from __future__ import annotations

import os
import subprocess
from pathlib import Path
from typing import Mapping

from ..handover import Handover, HandoverBase, HandoverError

__all__ = ["ci_context", "load", "load_at_ref"]


def ci_context(environ: Mapping[str, str] | None = None) -> dict:
    """``{"ci_run_url", "author", "version"}`` from GitHub Actions or GitLab CI variables (empty when unknown)."""
    env = dict(os.environ if environ is None else environ)
    if env.get("GITHUB_ACTIONS") == "true" or env.get("GITHUB_RUN_ID"):
        server = env.get("GITHUB_SERVER_URL", "https://github.com")
        repo = env.get("GITHUB_REPOSITORY", "")
        return {"ci_run_url": f"{server}/{repo}/actions/runs/{env.get('GITHUB_RUN_ID', '')}" if repo else "",
                "author": f"github:{env.get('GITHUB_ACTOR', '')}" if env.get("GITHUB_ACTOR") else "",
                "version": env.get("GITHUB_SHA", "")}
    if env.get("GITLAB_CI"):
        return {"ci_run_url": env.get("CI_PIPELINE_URL", ""),
                "author": f"gitlab:{env.get('GITLAB_USER_LOGIN', '')}" if env.get("GITLAB_USER_LOGIN") else "",
                "version": env.get("CI_COMMIT_SHA", "")}
    return {"ci_run_url": "", "author": "", "version": ""}


def _parse(text: str, name: str) -> HandoverBase:
    if name.endswith(".json"):
        import json
        return Handover.from_doc(json.loads(text))
    import yaml  # type: ignore[import-untyped]
    return Handover.from_doc(yaml.safe_load(text))


def load(path: str | os.PathLike) -> HandoverBase:
    p = Path(path)
    return _parse(p.read_text(encoding="utf-8"), p.name)


def load_at_ref(path: str | os.PathLike, ref: str) -> HandoverBase | None:
    """The handover file as it was at a git ref, or None when the file did not exist there (its first version)."""
    p = Path(path)
    if ref.startswith("-") or any(c in ref for c in "\n\x00"):
        raise HandoverError(f"not a git ref: {ref!r}")
    top = subprocess.run(["git", "rev-parse", "--show-toplevel"], cwd=p.resolve().parent, capture_output=True,
                         text=True, check=False)
    if top.returncode != 0:
        raise HandoverError(f"{p} is not in a git checkout")
    rel = p.resolve().relative_to(Path(top.stdout.strip()).resolve()).as_posix()
    shown = subprocess.run(["git", "show", f"{ref}:{rel}"], cwd=top.stdout.strip(), capture_output=True, text=True,
                           check=False)
    if shown.returncode != 0:
        if "does not exist" in shown.stderr or "exists on disk, but not in" in shown.stderr:
            return None
        raise HandoverError(f"git show {ref}:{rel} failed: {shown.stderr.strip()}")
    return _parse(shown.stdout, p.name)
