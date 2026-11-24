import configparser
from pathlib import Path

_SUPERVISORD_CONF = Path(__file__).resolve().parents[2] / "supervisord.conf"


def _program_command(program: str) -> list[str]:
    parser = configparser.RawConfigParser()
    parser.read(_SUPERVISORD_CONF, encoding="utf-8")
    return parser.get(f"program:{program}", "command").split()


def test_x11vnc_listens_on_the_loopback_address_only() -> None:
    # when
    command = _program_command("x11vnc")

    # then
    assert "-localhost" in command
    assert "-listen" not in command


def test_x11vnc_lets_a_second_viewer_join_the_same_screen() -> None:
    # when
    command = _program_command("x11vnc")

    # then
    assert "-shared" in command
    assert "-localhost" in command


def test_websockify_reaches_x11vnc_over_the_loopback_address() -> None:
    # when
    command = _program_command("novnc")

    # then
    assert command[0] == "websockify"
    assert command[-1] == "localhost:5900"


_HUMAN_SCREEN = "%(ENV_NOVNC_DISPLAY)s"
_AUTOMATIC_SCREEN = "%(ENV_AUTOMATIC_BROWSER_DISPLAY)s"


def _parsed_config() -> configparser.RawConfigParser:
    parser = configparser.RawConfigParser()
    parser.read(_SUPERVISORD_CONF, encoding="utf-8")

    return parser


def _programs() -> dict[str, list[str]]:
    parser = _parsed_config()

    return {
        section.removeprefix("program:"): parser.get(section, "command").split()
        for section in parser.sections()
        if section.startswith("program:")
    }


def _programs_running(executable: str) -> dict[str, list[str]]:
    return {name: command for name, command in _programs().items() if command[0] == executable}


def test_exactly_one_x11vnc_program_shows_the_human_screen_only() -> None:
    # when
    viewers = _programs_running("x11vnc")

    # then
    assert list(viewers) == ["x11vnc"]
    command = viewers["x11vnc"]
    assert command[command.index("-display") + 1] == _HUMAN_SCREEN


def test_the_two_xvfb_programs_differ_only_in_their_screen_and_its_size() -> None:
    # when
    servers = _programs_running("Xvfb")

    # then
    assert servers["xvfb"][1] == _HUMAN_SCREEN
    assert servers["xvfb-automatic"][1] == _AUTOMATIC_SCREEN
    assert servers["xvfb"][4] == "%(ENV_NOVNC_DISPLAY_SIZE)sx24"
    assert servers["xvfb-automatic"][4] == "%(ENV_AUTOMATIC_BROWSER_DISPLAY_SIZE)sx24"
    assert servers["xvfb"][:1] + servers["xvfb"][2:4] + servers["xvfb"][5:] == (
        servers["xvfb-automatic"][:1] + servers["xvfb-automatic"][2:4] + servers["xvfb-automatic"][5:]
    )
    assert len(servers) == 2


def test_each_screen_has_its_own_fluxbox() -> None:
    # when
    window_managers = _programs_running("fluxbox")

    # then
    assert window_managers == {
        "fluxbox": ["fluxbox", "-display", _HUMAN_SCREEN],
        "fluxbox-automatic": ["fluxbox", "-display", _AUTOMATIC_SCREEN],
    }


def test_the_second_screen_starts_with_the_first_and_its_window_manager_with_the_first_one() -> None:
    # given
    parser = _parsed_config()

    # when
    priorities = {name: parser.get(f"program:{name}", "priority") for name in _programs()}

    # then
    assert priorities["xvfb-automatic"] == priorities["xvfb"]
    assert priorities["fluxbox-automatic"] == priorities["fluxbox"]


def test_the_service_process_draws_on_the_automatic_screen() -> None:
    # given
    parser = _parsed_config()

    # when
    environment = parser.get("program:uvicorn", "environment")

    # then
    assert environment == f'DISPLAY="{_AUTOMATIC_SCREEN}"'


_AUTOMATIC_SCREEN_HOME = "/home/webhunter/.automatic-screen"
_DOCKERFILE = _SUPERVISORD_CONF.parent / "Dockerfile"


def test_the_two_fluxbox_programs_keep_their_settings_in_different_homes() -> None:
    # given
    parser = _parsed_config()

    # when
    automatic_environment = parser.get("program:fluxbox-automatic", "environment")

    # then
    assert automatic_environment == f'HOME="{_AUTOMATIC_SCREEN_HOME}"'
    assert not parser.has_option("program:fluxbox", "environment")


def test_the_image_creates_the_home_of_the_automatic_window_manager_for_the_service_user() -> None:
    # when
    dockerfile = _DOCKERFILE.read_text(encoding="utf-8")

    # then
    assert f"install -d -m 0700 -o webhunter -g webhunter {_AUTOMATIC_SCREEN_HOME}" in dockerfile


def test_each_fluxbox_retries_while_its_screen_comes_up() -> None:
    # given
    parser = _parsed_config()

    # when
    retries = {name: parser.get(f"program:{name}", "startretries") for name in _programs_running("fluxbox")}

    # then
    assert retries == {"fluxbox": "10", "fluxbox-automatic": "10"}
