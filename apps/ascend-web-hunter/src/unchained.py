from typing import NoReturn


def raise_unchained(error: Exception) -> NoReturn:
    """Raise *error* with no cause and no context, even from an ``except`` or the exit of a ``with`` block."""
    try:
        raise error
    except type(error):
        error.__cause__ = error.__context__ = None
        raise
