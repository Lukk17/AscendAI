"""Cardinality-capped registrable-domain label for Prometheus metrics.

Once the number of distinct domains seen exceeds DOMAIN_METRIC_CARDINALITY_CAP,
any new domain is bucketed under the reserved label value "other".  Domains
already seen before the cap was reached keep their real label.
"""

from typing import Final
from urllib.parse import urlsplit

from src.config.config import settings
from src.session.site import fits_host_lengths, registrable_site

OTHER_LABEL: Final[str] = "other"

_SCHEME_SEPARATOR: Final[str] = "://"

_seen_domains: set[str] = set()


def _extract_registrable(url: str) -> str:
    """The site of the host of *url* (e.g. 'linkedin.com'), its address when it has none, or "other" for a
    host no site can have."""
    has_scheme = _SCHEME_SEPARATOR in url
    host = (urlsplit(url).hostname or "") if has_scheme else url
    if not fits_host_lengths(host):
        return OTHER_LABEL
    site = registrable_site(host)
    if site is not None:
        return site

    return url.split("/")[2] if has_scheme else url


def domain_label(url: str) -> str:
    """Return the Prometheus label value for the registrable domain of ``url``.

    New domains are admitted until the cardinality cap is reached; beyond the
    cap every previously-unseen domain maps to "other".
    """
    domain = _extract_registrable(url)
    if domain in _seen_domains:
        return domain
    if len(_seen_domains) >= settings.DOMAIN_METRIC_CARDINALITY_CAP:
        return OTHER_LABEL
    _seen_domains.add(domain)
    return domain
