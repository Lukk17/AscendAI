"""Both compose files hand every secret of the service to its container as a compose secret file, so none of
them is in the configured environment of the container or of any process started in it."""

from pathlib import Path
from typing import Final

import pytest

from src.config.secret_files import SECRET_SETTINGS, file_setting

_REPOSITORY: Final[Path] = Path(__file__).resolve().parents[4]
_COMPOSE_FILES: Final[dict[str, Path]] = {
    "development": _REPOSITORY / "compose.ascend-web-hunter.yaml",
    "standalone": _REPOSITORY / "apps/ascend-web-hunter/deploy-standalone/compose.yaml",
}
_SERVICE: Final[str] = "  ascend-web-hunter:"
_SECRETS_FOLDER: Final[str] = "/run/secrets"


def _service_lines(compose: Path) -> list[str]:
    lines = compose.read_text(encoding="utf-8").splitlines()
    start = lines.index(_SERVICE) + 1
    end = next(at for at in range(start, len(lines)) if lines[at].startswith("  ") and lines[at][2] != " ")

    return [line.strip() for line in lines[start:end]]


def _secret_target(name: str) -> str:
    return name.lower()


@pytest.mark.parametrize("compose", sorted(_COMPOSE_FILES))
@pytest.mark.parametrize("name", SECRET_SETTINGS)
def test_a_secret_is_no_variable_of_the_service_container(compose: str, name: str) -> None:
    # when
    lines = _service_lines(_COMPOSE_FILES[compose])

    # then
    assert not [line for line in lines if line.startswith((f"- {name}=", f"{name}:"))]


@pytest.mark.parametrize("compose", sorted(_COMPOSE_FILES))
@pytest.mark.parametrize("name", SECRET_SETTINGS)
def test_a_secret_reaches_the_service_as_a_file_its_file_setting_names(compose: str, name: str) -> None:
    # when
    lines = _service_lines(_COMPOSE_FILES[compose])

    # then
    target = _secret_target(name)
    assert f"- {file_setting(name)}={_SECRETS_FOLDER}/{target}" in lines
    assert f"target: {target}" in lines
