"""The site of a host: its registrable domain under the public and the private suffix lists.

Two owners of one private suffix such as ``github.io`` are two sites, so ``alice.github.io`` and
``bob.github.io`` never share a stored session, a replayed cookie or a key named after the site.
"""

from typing import Final

import tldextract

HOST_MAX_CHARACTERS: Final[int] = 253
LABEL_MAX_CHARACTERS: Final[int] = 63

_LABEL_SEPARATOR: Final[str] = "."

_SITE_EXTRACT = tldextract.TLDExtract(suffix_list_urls=(), cache_dir=None, include_psl_private_domains=True)


def registrable_site(host: str) -> str | None:
    """The registrable domain of *host*, or None for a host with none, such as an address, a suffix or a
    host longer than `fits_host_lengths` allows."""
    if not fits_host_lengths(host):
        return None
    extracted = _SITE_EXTRACT(host)
    if extracted.domain and extracted.suffix:
        return f"{extracted.domain}.{extracted.suffix}"

    return None


def is_public_suffix(host: str) -> bool:
    """True when *host* itself is a public or a private suffix, such as ``co.uk`` or ``github.io``, or a
    host longer than `fits_host_lengths` allows, which no site can have."""
    return not fits_host_lengths(host) or not _SITE_EXTRACT(host).domain


def fits_host_lengths(host: str) -> bool:
    """True when *host*, one trailing dot not counted, has at most HOST_MAX_CHARACTERS characters and no
    label of more than LABEL_MAX_CHARACTERS.
    """
    name = host.removesuffix(_LABEL_SEPARATOR)

    return len(name) <= HOST_MAX_CHARACTERS and all(
        len(label) <= LABEL_MAX_CHARACTERS for label in name.split(_LABEL_SEPARATOR)
    )
