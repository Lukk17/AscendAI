import pytest
from pydantic import ValidationError

from src.config.config import settings
from src.download.errors import InvalidFileNameError
from src.download.models import (
    DENIED_EXTENSIONS,
    FALLBACK_FILE_NAME,
    FILE_NAME_FIELD_MAX_LENGTH,
    DownloadRequest,
    KeepRequest,
    check_caller_name,
    clean_server_name,
    final_name,
    server_name,
)
from src.download.sniffing import SniffedType

_LIMIT = settings.DOWNLOAD_FILE_NAME_MAX_LENGTH
_PDF = SniffedType("pdf", "pdf", "application/pdf")
_ZIP = SniffedType("archive", "zip", "application/zip")
_TEXT = SniffedType("text", "txt", "text/plain; charset=utf-8")
_PNG = SniffedType("image", "png", "image/png")


@pytest.mark.parametrize(
    ("name", "reason"),
    [
        ("", "must not be empty"),
        ("a" * (_LIMIT + 1), f"at most {_LIMIT} characters"),
        ("docs/datasheet.pdf", "path separator"),
        ("docs\\datasheet.pdf", "path separator"),
        ("data\x07sheet.pdf", "control character"),
        ("data‎sheet.pdf", "control character"),
        ("C:datasheet.pdf", "path separator"),
        ("what?.pdf", "path separator"),
        ('quote".pdf', "path separator"),
        ("a<b>.pdf", "path separator"),
        ("pipe|.pdf", "path separator"),
        ("star*.pdf", "path separator"),
        (".hidden.pdf", "must not start with a dot"),
        *((f"setup.{extension}", f"must not end in .{extension}") for extension in sorted(DENIED_EXTENSIONS)),
        ("SETUP.EXE", "must not end in .exe"),
        ("evil.exe.", "must not end in .exe"),
        ("evil.exe ", "must not end in .exe"),
        ("evil.exe . ", "must not end in .exe"),
        ("datasheet.pdf ", "must not end in a space or a dot"),
        ("datasheet.pdf.", "must not end in a space or a dot"),
        ("datasheet. ", "must not end in a space or a dot"),
    ],
)
def test_a_caller_name_breaking_a_rule_is_refused(name: str, reason: str) -> None:
    # when / then
    with pytest.raises(InvalidFileNameError, match=reason.replace("?", r"\?").replace(".", r"\.")):
        check_caller_name(name, _LIMIT)


def test_a_caller_name_at_the_limit_is_accepted() -> None:
    # given
    name = "a" * (_LIMIT - 4) + ".pdf"

    # when
    accepted = check_caller_name(name, _LIMIT)

    # then
    assert accepted == name


def test_a_lower_limit_setting_refuses_a_shorter_name() -> None:
    # when / then
    with pytest.raises(InvalidFileNameError, match="at most 10 characters"):
        check_caller_name("datasheet-1.pdf", 10)


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("..\\..\\etc/passwd.txt", "etcpasswd.txt"),
        ("  .secret.pdf ", "secret.pdf"),
        ("LM317:rev\tA?.pdf", "LM317revA.pdf"),
        ("///", None),
        ("...", None),
    ],
)
def test_a_server_name_is_cleaned_instead_of_refused(raw: str, expected: str | None) -> None:
    # when
    cleaned = clean_server_name(raw, _LIMIT)

    # then
    assert cleaned == expected


def test_a_long_server_name_is_cut_keeping_its_extension_at_the_default() -> None:
    # given
    raw = "x" * 300 + ".pdf"

    # when
    cleaned = clean_server_name(raw, _LIMIT)

    # then
    assert cleaned is not None
    assert len(cleaned) == _LIMIT
    assert cleaned.endswith(".pdf")


def test_a_limit_too_small_for_the_extension_cuts_the_whole_name() -> None:
    # when
    cleaned = clean_server_name("datasheet.pdf", 3)

    # then
    assert cleaned == "dat"


@pytest.mark.parametrize(
    ("headers", "url", "expected"),
    [
        (
            {"content-disposition": "attachment; filename*=UTF-8''Zestawienie%20%C5%BC%C3%B3%C5%82te.pdf"},
            "https://files.example.test/get?id=1",
            "Zestawienie żółte.pdf",
        ),
        (
            {"content-disposition": 'attachment; filename="LM317.pdf"'},
            "https://files.example.test/x",
            "LM317.pdf",
        ),
        (
            {"content-disposition": 'inline; filename="../../boot.ini"'},
            "https://x.example.test/a",
            "boot.ini",
        ),
        ({}, "https://files.example.test/docs/LM317%20datasheet.pdf?token=abc", "LM317 datasheet.pdf"),
        ({"content-disposition": "attachment"}, "https://files.example.test/", FALLBACK_FILE_NAME),
        ({}, "https://files.example.test/%2F%2F", FALLBACK_FILE_NAME),
    ],
)
def test_the_server_name_comes_from_the_disposition_then_the_path_then_the_fallback(
    headers: dict[str, str], url: str, expected: str
) -> None:
    # when
    name = server_name(headers, url, _LIMIT)

    # then
    assert name == expected


@pytest.mark.parametrize(
    ("name", "sniffed", "expected"),
    [
        ("datasheet.pdf", _PDF, "datasheet.pdf"),
        ("datasheet.pdf", _ZIP, "datasheet.zip"),
        ("datasheet", _PDF, "datasheet.pdf"),
        ("board.kicad_sch", _TEXT, "board.kicad_sch"),
        ("notes.txt", _PNG, "notes.png"),
        ("photo.jpg", _PNG, "photo.jpg"),
        ("page.html", _PDF, "page.pdf"),
        ("board.tar.gz", _PDF, "board.tar.pdf"),
    ],
)
def test_a_missing_or_foreign_extension_is_replaced_by_the_sniffed_one(
    name: str, sniffed: SniffedType, expected: str
) -> None:
    # when
    stored = final_name(name, sniffed, _LIMIT)

    # then
    assert stored == expected


@pytest.mark.parametrize(
    ("name", "sniffed", "expected"),
    [
        ("a.url", _TEXT, "a.txt"),
        ("a.url", _PDF, "a.pdf"),
        ("a.exe", _TEXT, "a.txt"),
        ("a.docm", _ZIP, "a.zip"),
        ("a.svg", _PNG, "a.png"),
        ("board.kicad_pcb", _TEXT, "board.kicad_pcb"),
        ("board.kicad_pcb", _PDF, "board.pdf"),
        ("report.docx", _TEXT, "report.txt"),
        ("notes.pdf", _TEXT, "notes.txt"),
    ],
)
def test_an_extension_outside_the_allow_list_of_the_sniffed_family_is_replaced(
    name: str, sniffed: SniffedType, expected: str
) -> None:
    # when
    stored = final_name(name, sniffed, _LIMIT)

    # then
    assert stored == expected


def test_an_xml_file_is_stored_with_the_txt_extension() -> None:
    # when
    stored = final_name("feed.xml", _TEXT, _LIMIT)

    # then
    assert stored == "feed.txt"


@pytest.mark.parametrize(
    "extension",
    [
        "txt",
        "csv",
        "tsv",
        "md",
        "json",
        "log",
        "kicad_sch",
        "kicad_pcb",
        "kicad_pro",
        "kicad_sym",
        "kicad_mod",
        "sch",
        "brd",
        "lbr",
        "gbr",
        "gtl",
        "gbl",
        "gto",
        "gbo",
        "gts",
        "gbs",
        "gtp",
        "gbp",
        "gko",
        "gm1",
        "g1",
        "g2",
        "drl",
        "xln",
        "step",
        "stp",
        "cir",
        "net",
        "sp",
        "spi",
        "asc",
        "asy",
    ],
)
def test_every_text_extension_of_the_allow_list_is_kept_on_a_text_file(extension: str) -> None:
    # when
    stored = final_name(f"board.{extension}", _TEXT, _LIMIT)

    # then
    assert stored == f"board.{extension}"


def test_a_server_name_ending_in_url_on_a_text_body_is_stored_as_txt() -> None:
    # given
    name = server_name({}, "https://files.example.test/a.url", _LIMIT)

    # when
    stored = final_name(name, _TEXT, _LIMIT)

    # then
    assert (name, stored) == ("a.url", "a.txt")


def test_a_replaced_extension_keeps_the_name_within_the_limit() -> None:
    # given
    name = "y" * _LIMIT

    # when
    stored = final_name(name, _PDF, _LIMIT)

    # then
    assert len(stored) == _LIMIT
    assert stored.endswith(".pdf")


def test_the_request_model_bounds_the_url_and_the_family() -> None:
    # when / then
    with pytest.raises(ValidationError):
        DownloadRequest(url="https://files.example.test/" + "a" * 3000)
    with pytest.raises(ValidationError):
        DownloadRequest.model_validate({"url": "https://files.example.test/a", "expected_type": "executable"})


def test_the_request_model_accepts_a_full_call() -> None:
    # when
    request = DownloadRequest(
        url="https://files.example.test/a.pdf", expected_type="pdf", file_name="a.pdf", profile="work"
    )

    # then
    assert request.expected_type == "pdf"
    assert request.profile == "work"


@pytest.mark.parametrize("model", [DownloadRequest, KeepRequest])
def test_a_file_name_field_longer_than_its_bound_is_refused_by_the_model(
    model: type[DownloadRequest | KeepRequest],
) -> None:
    # given
    fields = {"url": "https://files.example.test/a.pdf"} if model is DownloadRequest else {}

    # when / then
    with pytest.raises(ValidationError):
        model.model_validate({**fields, "file_name": "a" * (FILE_NAME_FIELD_MAX_LENGTH + 1)})
    assert (
        model.model_validate({**fields, "file_name": "a" * FILE_NAME_FIELD_MAX_LENGTH}).file_name is not None
    )
