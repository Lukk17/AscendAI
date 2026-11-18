#!/bin/sh
set -eu

X11VNC_PASSWORD_FILE=/run/vnc/passwd
VNC_PASSWORD_MAX_BYTES=1000
CARRIAGE_RETURN="$(printf '\r')"
TAB="$(printf '\t')"
LINE_FEED='
'

refuse_password() {
    echo "[AscendWebHunter] VNC_PASSWORD is refused, nothing is started: it may hold at most 1000 bytes, may not be only spaces, may not start or end with a space or a tab, may not start with #, and may not hold a line break, a null byte or a keyword of the x11vnc password file. A password file may end with one line feed." >&2
    exit 1
}

if [ -n "${VNC_PASSWORD_FILE:-}" ]; then
    if [ -n "${VNC_PASSWORD:-}" ]; then
        echo "[AscendWebHunter] VNC_PASSWORD and VNC_PASSWORD_FILE are both set, nothing is started: set only one of them." >&2
        exit 1
    fi
    if [ ! -f "${VNC_PASSWORD_FILE}" ]; then
        echo "[AscendWebHunter] VNC_PASSWORD_FILE is refused, nothing is started: it does not name a file." >&2
        exit 1
    fi
    VNC_PASSWORD=""
    if [ -s "${VNC_PASSWORD_FILE}" ]; then
        if [ ! -r "${VNC_PASSWORD_FILE}" ]; then
            echo "[AscendWebHunter] VNC_PASSWORD_FILE is refused, nothing is started: the service user cannot read the file." >&2
            exit 1
        fi
        VNC_PASSWORD_FILE_BYTES="$(wc -c < "${VNC_PASSWORD_FILE}")"
        if [ "${VNC_PASSWORD_FILE_BYTES}" -gt "$((VNC_PASSWORD_MAX_BYTES + 1))" ]; then
            refuse_password
        fi
        VNC_PASSWORD="$(cat "${VNC_PASSWORD_FILE}" && printf x)"
        VNC_PASSWORD="${VNC_PASSWORD%x}"
        case "${VNC_PASSWORD}" in
            *"${LINE_FEED}")
                VNC_PASSWORD="${VNC_PASSWORD%"${LINE_FEED}"}"
                VNC_PASSWORD_FILE_BYTES="$((VNC_PASSWORD_FILE_BYTES - 1))"
                ;;
        esac
        if [ "$(printf '%s' "${VNC_PASSWORD}" | wc -c)" -ne "${VNC_PASSWORD_FILE_BYTES}" ]; then
            refuse_password
        fi
    fi
fi

if [ -n "${VNC_PASSWORD:-}" ]; then
    if [ "$(printf '%s' "${VNC_PASSWORD}" | wc -c)" -gt "${VNC_PASSWORD_MAX_BYTES}" ]; then
        refuse_password
    fi
    case "${VNC_PASSWORD}" in
        '#'* | ' '* | "${TAB}"* | *' ' | *"${TAB}" | *__SKIP__* | *__COMM__* | *__EMPTY__* | *__BEGIN_VIEWONLY__* | *"${CARRIAGE_RETURN}"* | *"${LINE_FEED}"*)
            refuse_password
            ;;
    esac
    mkdir -p "$(dirname "${X11VNC_PASSWORD_FILE}")"
    (umask 077 && printf '%s\n' "${VNC_PASSWORD}" > "${X11VNC_PASSWORD_FILE}")
    chmod 600 "${X11VNC_PASSWORD_FILE}"
    X11VNC_AUTH_FLAG="-passwdfile ${X11VNC_PASSWORD_FILE}"
    echo "[AscendWebHunter] VNC authentication enabled. The VNC protocol truncates passwords to 8 characters."
else
    X11VNC_AUTH_FLAG="-nopw"
    echo "[AscendWebHunter] WARNING: VNC_PASSWORD is unset. The NoVNC desktop on port 7900 accepts any client without authentication. Do not publish or tunnel port 7900 while it is in this state."
fi

unset VNC_PASSWORD VNC_PASSWORD_FILE
export X11VNC_AUTH_FLAG

python -m src.config.startup_check

exec "$@"
