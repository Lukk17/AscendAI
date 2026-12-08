"""Both compose files start the service container with the seccomp profile that lets Chromium build its
sandbox, Docker's default profile plus one rule that allows `clone` and `unshare`."""

import json
from pathlib import Path
from typing import Any, Final

import pytest

_REPOSITORY: Final[Path] = Path(__file__).resolve().parents[4]
_STANDALONE: Final[Path] = _REPOSITORY / "apps/ascend-web-hunter/deploy-standalone"
_PROFILES: Final[dict[Path, str]] = {
    _REPOSITORY / "compose.ascend-web-hunter.yaml": "./infra/web-hunter-seccomp/chromium-sandbox.json",
    _STANDALONE / "compose.yaml": "./seccomp/chromium-sandbox.json",
}
_SERVICE: Final[str] = "  ascend-web-hunter:"
_ADDED_RULE: Final[dict[str, Any]] = {"names": ["clone", "unshare"], "action": "SCMP_ACT_ALLOW"}


def _security_options(compose: Path) -> list[str]:
    lines = compose.read_text(encoding="utf-8").splitlines()
    start = lines.index("    security_opt:", lines.index(_SERVICE)) + 1
    end = next(at for at in range(start, len(lines)) if not lines[at].startswith("      - "))

    return [line.strip().removeprefix("- ") for line in lines[start:end]]


@pytest.mark.parametrize("compose", _PROFILES, ids=["development", "standalone"])
def test_the_service_container_runs_with_the_profile_that_allows_the_chromium_sandbox(compose: Path) -> None:
    # when
    options = _security_options(compose)

    # then
    assert options == [f"seccomp={_PROFILES[compose]}"]


@pytest.mark.parametrize("compose", _PROFILES, ids=["development", "standalone"])
def test_the_profile_refuses_by_default_and_adds_one_rule_that_allows_clone_and_unshare(
    compose: Path,
) -> None:
    # when
    profile = json.loads((compose.parent / _PROFILES[compose]).read_text(encoding="utf-8"))

    # then
    assert profile["defaultAction"] == "SCMP_ACT_ERRNO"
    allowed_to_everyone = [
        rule
        for rule in profile["syscalls"]
        if {"clone", "unshare"} & set(rule["names"])
        and rule["action"] == "SCMP_ACT_ALLOW"
        and not rule.get("includes")
        and not rule.get("args")
    ]
    assert allowed_to_everyone == [_ADDED_RULE]
