from src.session.stored_cookies import StoredCookie, StoredCookies


def site_cookies(values: dict[str, str], domain: str = "example.com") -> StoredCookies:
    """Domain cookies of *domain* holding *values*, sent to every host of it over http and https."""
    return StoredCookies(
        tuple(StoredCookie(name, value, domain, host_only=False) for name, value in values.items())
    )


def cookie_values(cookies: StoredCookies) -> dict[str, str]:
    return {cookie.name: cookie.value for cookie in cookies.cookies}
