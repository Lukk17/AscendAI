from src.reader.cloudflare.cookie_manager import StoredReplay
from src.session.stored_cookies import StoredCookie, StoredCookies


def site_cookies(values: dict[str, str], domain: str = "example.com") -> StoredCookies:
    """Domain cookies of *domain* holding *values*, sent to every host of it over http and https."""
    return StoredCookies(
        tuple(StoredCookie(name, value, domain, host_only=False) for name, value in values.items())
    )


def site_replay(
    values: dict[str, str], domain: str = "example.com", user_agent: str | None = None
) -> StoredReplay:
    """A replay of domain cookies of *domain* holding *values*, and of *user_agent*."""
    cookies = [
        {"name": name, "value": value, "domain": f".{domain}", "path": "/"} for name, value in values.items()
    ]

    return StoredReplay(storage_state={"cookies": cookies, "origins": []}, user_agent=user_agent)


def address_replay(values: dict[str, str], address: str) -> StoredReplay:
    """A replay of host-only cookies of *address* holding *values*, the only kind a browser keeps for it."""
    cookies = [
        {"name": name, "value": value, "domain": address, "path": "/"} for name, value in values.items()
    ]

    return StoredReplay(storage_state={"cookies": cookies, "origins": []})


def cookie_values(cookies: StoredCookies) -> dict[str, str]:
    return {cookie.name: cookie.value for cookie in cookies.cookies}
