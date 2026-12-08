"""The 4b-camoufox tier restores a stored login, cookies, localStorage and IndexedDB, in a real Camoufox.

It keeps its drawn Firefox user agent (ADR-015 D1) and restores everything else the login holds.
Not part of the unit gate: excluded through `--ignore=tests/integration` in
`pyproject.toml`, run alone as `python -m pytest tests/integration -q --no-cov`.
"""

from typing import TYPE_CHECKING, Any, cast
from unittest.mock import AsyncMock, MagicMock, patch

from camoufox.async_api import AsyncCamoufox

from src.reader.cloudflare.cookie_manager import StoredReplay
from src.reader.strategies.camoufox_strategy import CamoufoxStrategy, _launch_kwargs
from src.validator.url_validator import URLValidator

if TYPE_CHECKING:
    from collections.abc import Callable

_URL = "https://app.example.com/dashboard"
_ORIGIN = "https://app.example.com"
_STORED_AGENT = "Mozilla/5.0 (X11; Linux x86_64) Chrome/148.0.0.0 Stored/1"
_LOGIN = {"fbase_key": "firebase:authUser:key:[DEFAULT]", "value": {"uid": "u1"}}
_READ_INDEXED_DB = """async () => {
  const open = indexedDB.open("firebaseLocalStorageDb");
  const database = await new Promise((resolve, reject) => {
    open.onsuccess = () => resolve(open.result);
    open.onerror = () => reject(open.error);
  });
  const read = database.transaction("firebaseLocalStorage").objectStore("firebaseLocalStorage").getAll();
  const records = await new Promise((resolve) => { read.onsuccess = () => resolve(read.result); });
  database.close();
  return records;
}"""


def _stored_state() -> dict[str, Any]:
    return {
        "cookies": [
            {
                "name": "session",
                "value": "s",
                "domain": "app.example.com",
                "path": "/",
                "expires": -1,
                "httpOnly": False,
                "secure": True,
                "sameSite": "Lax",
            }
        ],
        "origins": [
            {
                "origin": _ORIGIN,
                "localStorage": [{"name": "auth_token", "value": "signed-in"}],
                "indexedDB": [
                    {
                        "name": "firebaseLocalStorageDb",
                        "version": 1,
                        "stores": [
                            {
                                "name": "firebaseLocalStorage",
                                "autoIncrement": False,
                                "keyPath": "fbase_key",
                                "records": [{"value": _LOGIN}],
                                "indexes": [],
                            }
                        ],
                    }
                ],
            }
        ],
    }


def _validator() -> URLValidator:
    rules = MagicMock()
    rules.should_block.return_value = False

    return URLValidator(rules)


async def _fulfil(route: Any) -> None:
    await route.fulfill(status=200, content_type="text/html", body="<html><body>dashboard</body></html>")


async def test_the_camoufox_tier_restores_cookies_local_storage_and_indexed_db_with_its_own_agent() -> None:
    # given
    launch = cast("Callable[..., Any]", AsyncCamoufox)
    stored = AsyncMock(return_value=StoredReplay(storage_state=_stored_state()))

    # when
    async with launch(**_launch_kwargs()) as browser:
        with patch("src.reader.strategies.camoufox_strategy.cookie_manager.get_replay", new=stored):
            context = await CamoufoxStrategy(_validator())._create_context(browser, _URL, None)
        await context.route("**/*", _fulfil)
        page = await context.new_page()
        await page.goto(_URL, wait_until="load")
        cookies = await context.cookies(_URL)
        local_storage = await page.evaluate("localStorage.getItem('auth_token')")
        records = await page.evaluate(_READ_INDEXED_DB)
        agent = await page.evaluate("navigator.userAgent")
        await context.close()

    # then
    assert [(cookie["name"], cookie["value"]) for cookie in cookies] == [("session", "s")]
    assert local_storage == "signed-in"
    assert records == [_LOGIN]
    assert "Firefox" in agent
    assert agent != _STORED_AGENT
