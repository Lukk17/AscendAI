"""The site of a host: its registrable domain under the public and the private suffix lists.

Two owners of one private suffix such as ``github.io`` are two sites, so ``alice.github.io`` and
``bob.github.io`` never share a stored session, a replayed cookie or a key named after the site.
"""

import tldextract

_SITE_EXTRACT = tldextract.TLDExtract(suffix_list_urls=(), cache_dir=None, include_psl_private_domains=True)


def registrable_site(host: str) -> str | None:
    """The registrable domain of *host*, or None for a host with none, such as an address or a suffix."""
    extracted = _SITE_EXTRACT(host)
    if extracted.domain and extracted.suffix:
        return f"{extracted.domain}.{extracted.suffix}"

    return None


def is_public_suffix(host: str) -> bool:
    """True when *host* itself is a public or a private suffix, such as ``co.uk`` or ``github.io``."""
    return not _SITE_EXTRACT(host).domain
