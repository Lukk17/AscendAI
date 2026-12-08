from pathlib import Path

import pytest

COMPOSE = Path(__file__).resolve().parents[3] / "compose.yaml"


def _service_lines(service: str) -> list[str]:
    lines = COMPOSE.read_text(encoding="utf-8").splitlines()
    start = lines.index(f"  {service}:") + 1
    end = next(at for at in range(start, len(lines)) if lines[at][:2] == "  " and lines[at][2] != " ")

    return [line.strip() for line in lines[start:end]]


SECRETS_OF_SERVICE = {
    "ascend-memory": ("REDIS_URL", "LMSTUDIO_API_KEY", "OPENAI_API_KEY", "GEMINI_API_KEY"),
    "ascend-ocr": ("REDIS_URL", "OCR_RESULT_S3_ACCESS_KEY", "OCR_RESULT_S3_SECRET_KEY"),
    "ascend-audio-scribe": ("REDIS_URL", "OPENAI_API_KEY", "HF_TOKEN"),
}


@pytest.mark.parametrize(
    ("service", "name"),
    [(service, name) for service, names in SECRETS_OF_SERVICE.items() for name in names],
)
def test_a_service_gets_each_secret_as_a_file_and_never_as_a_variable(service: str, name: str) -> None:
    # given
    secret = name.lower()
    # when
    lines = _service_lines(service)
    # then
    assert not [line for line in lines if line.startswith((f"- {name}=", f"{name}:"))]
    assert f"- {name}_FILE=/run/secrets/{secret}" in lines
    assert lines[lines.index(f"target: {secret}") - 1] == f"- source: {secret}${{{name}:+_from_env}}"


def test_the_hugging_face_client_reads_the_token_file_for_the_calls_it_makes_without_a_token() -> None:
    assert "- HF_TOKEN_PATH=/run/secrets/hf_token" in _service_lines("ascend-audio-scribe")


@pytest.mark.parametrize("name", sorted({name for names in SECRETS_OF_SERVICE.values() for name in names}))
def test_a_secret_comes_from_its_variable_or_from_a_default_file_that_exists(name: str) -> None:
    # given
    lines = COMPOSE.read_text(encoding="utf-8").splitlines()
    # when
    default = lines[lines.index(f"  {name.lower()}:") + 1].strip()
    from_variable = lines[lines.index(f"  {name.lower()}_from_env:") + 1].strip()
    # then
    assert (COMPOSE.parent / default.removeprefix("file: ")).is_file()
    assert from_variable == f"environment: {name}"
