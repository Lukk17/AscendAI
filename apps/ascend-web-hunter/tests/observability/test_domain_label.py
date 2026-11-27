"""Tests for per-domain metric label with cardinality cap (task 7.2)."""

import time
from collections.abc import Iterator

import pytest

import src.observability.domain_label as dl_module
from src.observability.domain_label import domain_label


@pytest.fixture(autouse=True)
def reset_seen_domains() -> Iterator[None]:
    """Clear the module-level seen-domains set between tests."""
    dl_module._seen_domains.clear()
    yield
    dl_module._seen_domains.clear()


def test_known_domain_returns_registrable_domain() -> None:
    # when
    result = domain_label("https://linkedin.com/in/person")

    # then
    assert result == "linkedin.com"


def test_same_domain_returns_same_label_on_repeat() -> None:
    # given
    label1 = domain_label("https://example.com/a")

    # when
    label2 = domain_label("https://example.com/b")

    # then
    assert label1 == label2 == "example.com"


def test_domains_beyond_cap_return_other() -> None:
    # when
    with pytest.MonkeyPatch().context() as mp:
        mp.setattr("src.observability.domain_label.settings.DOMAIN_METRIC_CARDINALITY_CAP", 2)
        dl_module._seen_domains.clear()

        domain_label("https://site1.com/")
        domain_label("https://site2.com/")
        result = domain_label("https://site3.com/")

    # then
    assert result == "other"


def test_previously_seen_domain_keeps_label_after_cap_is_reached() -> None:
    """Domains admitted before the cap was hit keep their real label even after cap."""
    # when
    with pytest.MonkeyPatch().context() as mp:
        mp.setattr("src.observability.domain_label.settings.DOMAIN_METRIC_CARDINALITY_CAP", 2)
        dl_module._seen_domains.clear()

        label_first = domain_label("https://site1.com/")
        domain_label("https://site2.com/")  # fills the cap
        label_first_again = domain_label("https://site1.com/")

    # then
    assert label_first == "site1.com"
    assert label_first_again == "site1.com"


def test_domain_label_bare_hostname_without_scheme() -> None:
    """When the URL has no '://' the raw input is used as the label (line 23 else branch)."""
    # when
    result = domain_label("example.com")

    # then
    assert result == "example.com"


def test_domain_label_ip_address_fallback() -> None:
    """When tldextract cannot extract a registrable domain (e.g. bare IP), the
    fallback is the host of the URL, without its user, password or port."""
    # when
    result = domain_label("http://192.168.1.1/path")

    # then
    assert result == "192.168.1.1"


def test_strategy_counter_includes_domain_label() -> None:
    """The domain label must be accepted by STRATEGY_ATTEMPTS_TOTAL (3-label metric)."""
    # given
    from src.observability.metrics import STRATEGY_ATTEMPTS_TOTAL

    STRATEGY_ATTEMPTS_TOTAL.labels(strategy="1-beautifulsoup", outcome="success", domain="example.com").inc()
    from prometheus_client import generate_latest

    # when
    payload = generate_latest().decode()

    # then
    assert 'domain="example.com"' in payload


def test_a_host_under_a_private_suffix_is_labelled_by_its_site_as_a_stored_session_is() -> None:
    # when
    labels = [domain_label("https://alice.github.io/"), domain_label("https://bob.github.io/")]

    # then
    assert labels == ["alice.github.io", "bob.github.io"]


@pytest.mark.parametrize(
    "host",
    [
        pytest.param("xn--a-" + "a" * 200_000 + ".com", id="a-punycode-label-of-200000-characters"),
        pytest.param("a" * 64 + ".com", id="a-label-of-64-characters"),
        pytest.param(".".join(["a"] * 130) + ".com", id="a-host-of-263-characters"),
    ],
)
def test_a_host_no_site_can_have_is_labelled_other_within_one_second(host: str) -> None:
    # given
    started = time.perf_counter()

    # when
    label = domain_label(f"https://{host}/")

    # then
    assert time.perf_counter() - started < 1.0
    assert label == "other"


@pytest.mark.parametrize(
    ("url", "label"),
    [
        pytest.param("http://user:secret@1.2.3.4/a", "1.2.3.4", id="an-address-with-user-and-password"),
        pytest.param("http://secret@[2001:db8::1]:8080/", "2001:db8::1", id="an-ipv6-address-with-a-user"),
    ],
)
def test_the_label_of_an_address_carries_no_user_or_password(url: str, label: str) -> None:
    # when
    found = domain_label(url)

    # then
    assert found == label
    assert "secret" not in found
