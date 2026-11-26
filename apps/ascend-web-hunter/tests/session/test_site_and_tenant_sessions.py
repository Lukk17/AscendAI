import asyncio

import pytest

from src.session.site import is_public_suffix, registrable_site
from src.session.tenant_sessions import stored_sessions_allowed, stored_sessions_for, stored_sessions_serve


@pytest.mark.parametrize(
    ("host", "site"),
    [
        ("alice.github.io", "alice.github.io"),
        ("www.alice.github.io", "alice.github.io"),
        ("login.example.com", "example.com"),
        ("shop.example.co.uk", "example.co.uk"),
        ("github.io", None),
        ("93.184.216.34", None),
        ("localhost", None),
    ],
)
def test_the_site_of_a_host_counts_private_suffixes(host: str, site: str | None) -> None:
    # when
    found = registrable_site(host)

    # then
    assert found == site


@pytest.mark.parametrize(
    "host",
    [
        pytest.param("a" * 64 + ".example.com", id="label-of-64-characters"),
        pytest.param("xn--a-" + "b" * 1000 + ".example.com", id="punycode-label-of-1006-characters"),
        pytest.param(("a" * 63 + ".") * 3 + "a" * 62 + ".com", id="host-of-258-characters"),
    ],
)
def test_a_host_no_site_can_have_has_no_registrable_site_and_counts_as_a_suffix(host: str) -> None:
    # when / then
    assert (registrable_site(host), is_public_suffix(host)) == (None, True)


@pytest.mark.parametrize(("tenant", "serves"), [("default", True), ("e2e-dl-b", False), ("acme", False)])
def test_stored_sessions_serve_the_default_tenant_only(tenant: str, serves: bool) -> None:
    # when / then
    assert stored_sessions_serve(tenant) is serves


def test_stored_sessions_are_off_inside_the_block_of_another_tenant_and_on_again_after() -> None:
    # when
    with stored_sessions_for("e2e-dl-b"):
        inside = stored_sessions_allowed()
        with stored_sessions_for("default"):
            nested_default = stored_sessions_allowed()
        after_nested = stored_sessions_allowed()

    # then
    assert (inside, nested_default, after_nested, stored_sessions_allowed()) == (False, True, False, True)


async def test_a_task_started_inside_the_block_keeps_the_tenant_rule() -> None:
    # given
    async def allowed_in_task() -> bool:
        await asyncio.sleep(0)
        return stored_sessions_allowed()

    # when
    with stored_sessions_for("e2e-dl-b"):
        task = asyncio.create_task(allowed_in_task())
    allowed = await task

    # then
    assert allowed is False
