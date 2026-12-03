"""Both compose files hand every secret of the service to its container as a compose secret file, so none of
them is in the configured environment of the container or of any process started in it."""

import re
from collections.abc import Mapping
from pathlib import Path
from typing import Final

import pytest
from ascend_python_common.secret_files import file_setting

from src.config.secret_files import SECRET_SETTINGS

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


_INTERPOLATION: Final[re.Pattern[str]] = re.compile(
    r"\$\{(?P<name>[A-Z0-9_]+)(?P<colon>:?)\+(?P<word>[^}]*)\}"
)
_EXTRACTION_KEY: Final[str] = "EXTRACTION_LLM_API_KEY"
_ABSENT: Final[None] = None
_KEY_VALUES: Final[tuple[str | None, ...]] = (_ABSENT, "", "a-key")
_BASE_URLS: Final[tuple[str | None, ...]] = (
    _ABSENT,
    "",
    "https://llm.example.com/v1",
    "https://api.minimax.io/v1",
)
_BASE_URL_IDS: Final[tuple[str, ...]] = ("base-unset", "base-empty", "base-custom", "base-minimax")
_MINIMAX_IDS: Final[tuple[str, ...]] = ("minimax-unset", "minimax-empty", "minimax-set")
_KEY_IDS: Final[tuple[str, ...]] = ("key-unset", "key-empty", "key-set")
_EMPTY_DEFAULTS: Final[dict[str, str]] = {
    "development": "./infra/web-hunter-secret-defaults/empty",
    "standalone": "./secret-defaults/empty",
}


def _interpolated(text: str, environment: Mapping[str, str]) -> str:
    def replaced(match: re.Match[str]) -> str:
        value = environment.get(match["name"])
        applies = value is not None and (value != "" or not match["colon"])
        return match["word"] if applies else ""

    interpolated = _INTERPOLATION.sub(replaced, text)
    assert "$" not in interpolated

    return interpolated


def _secret_definitions(compose: Path) -> dict[str, tuple[str, str]]:
    lines = compose.read_text(encoding="utf-8").splitlines()
    start = lines.index("secrets:") + 1
    end = next(
        (at for at in range(start, len(lines)) if lines[at] and not lines[at].startswith(" ")), len(lines)
    )
    definitions: dict[str, tuple[str, str]] = {}
    for at in range(start, end - 1):
        name, source = lines[at], lines[at + 1].strip()
        if name.startswith("  ") and not name.startswith("   ") and name.endswith(":"):
            kind, _, value = source.partition(": ")
            definitions[name.strip().removesuffix(":")] = (kind, value)

    return definitions


def _source_of(compose: Path, name: str, environment: Mapping[str, str]) -> tuple[str, str]:
    lines = _service_lines(compose)
    target = lines.index(f"target: {_secret_target(name)}")
    source = lines[target - 1].removeprefix("- source: ")

    return _secret_definitions(compose)[_interpolated(source, environment)]


def _environment(**values: str | None) -> dict[str, str]:
    return {name: value for name, value in values.items() if value is not None}


@pytest.mark.parametrize("compose", sorted(_COMPOSE_FILES))
@pytest.mark.parametrize("name", [name for name in SECRET_SETTINGS if name != _EXTRACTION_KEY])
def test_a_secret_set_in_the_environment_reaches_the_service_from_that_variable(
    compose: str, name: str
) -> None:
    # when
    source = _source_of(_COMPOSE_FILES[compose], name, {name: "a-value"})

    # then
    assert source == ("environment", name)


@pytest.mark.parametrize("compose", sorted(_COMPOSE_FILES))
@pytest.mark.parametrize("name", SECRET_SETTINGS)
@pytest.mark.parametrize("value", [_ABSENT, ""], ids=["unset", "empty"])
def test_a_secret_left_unset_reaches_the_service_from_its_default_file(
    compose: str, name: str, value: str | None
) -> None:
    # when
    source = _source_of(_COMPOSE_FILES[compose], name, _environment(**{name: value}))

    # then
    assert source[0] == "file"


@pytest.mark.parametrize("name", ["PROXY_URL", "CRAWL_PROXY_URL"])
@pytest.mark.parametrize("compose", sorted(_COMPOSE_FILES))
def test_an_unset_proxy_reaches_the_service_as_an_empty_file(compose: str, name: str) -> None:
    # when
    source = _source_of(_COMPOSE_FILES[compose], name, {})

    # then
    assert source == ("file", _EMPTY_DEFAULTS[compose])


def _expected_development_extraction_key(
    extraction_key: str | None, minimax_key: str | None, base_url: str | None
) -> tuple[str, str]:
    if extraction_key:
        return ("environment", _EXTRACTION_KEY)
    if minimax_key and base_url is None:
        return ("environment", "MINIMAX_API_KEY")

    return ("file", _EMPTY_DEFAULTS["development"])


@pytest.mark.parametrize("base_url", _BASE_URLS, ids=_BASE_URL_IDS)
@pytest.mark.parametrize("minimax_key", _KEY_VALUES, ids=_MINIMAX_IDS)
@pytest.mark.parametrize("extraction_key", _KEY_VALUES, ids=_KEY_IDS)
def test_the_development_extraction_key_falls_back_to_minimax_only_while_the_base_url_is_unset(
    extraction_key: str | None, minimax_key: str | None, base_url: str | None
) -> None:
    # given
    environment = _environment(
        EXTRACTION_LLM_API_KEY=extraction_key, MINIMAX_API_KEY=minimax_key, EXTRACTION_LLM_BASE_URL=base_url
    )

    # when
    source = _source_of(_COMPOSE_FILES["development"], _EXTRACTION_KEY, environment)

    # then
    assert source == _expected_development_extraction_key(extraction_key, minimax_key, base_url)


@pytest.mark.parametrize("base_url", _BASE_URLS, ids=_BASE_URL_IDS)
@pytest.mark.parametrize("minimax_key", _KEY_VALUES, ids=_MINIMAX_IDS)
@pytest.mark.parametrize("extraction_key", _KEY_VALUES, ids=_KEY_IDS)
def test_the_standalone_extraction_key_never_falls_back_to_minimax(
    extraction_key: str | None, minimax_key: str | None, base_url: str | None
) -> None:
    # given
    environment = _environment(
        EXTRACTION_LLM_API_KEY=extraction_key, MINIMAX_API_KEY=minimax_key, EXTRACTION_LLM_BASE_URL=base_url
    )

    # when
    source = _source_of(_COMPOSE_FILES["standalone"], _EXTRACTION_KEY, environment)

    # then
    expected = ("environment", _EXTRACTION_KEY) if extraction_key else ("file", _EMPTY_DEFAULTS["standalone"])
    assert source == expected
