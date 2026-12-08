from typing import Any


def doubling_encoded_array(levels: int) -> dict[str, Any]:
    """An encoded array holding the one below it twice, in full and by reference, over *levels* levels."""
    array: dict[str, Any] = {"a": [1], "id": 1}
    for identifier in range(2, levels + 2):
        array = {"a": [array, {"ref": array["id"]}], "id": identifier}

    return array


def value_holding(field: str, encoded: dict[str, Any], identifier: int = 0) -> dict[str, Any]:
    """An encoded object whose *field* holds *encoded*."""
    return {"o": [{"k": field, "v": encoded}], "id": identifier}


def value_referencing_a_chain(field: str, length: int) -> dict[str, Any]:
    """An encoded object whose *field* holds by reference the last of *length* arrays, each holding the one
    before it by reference, so *field* nests *length* levels deep and every array is reached once."""
    chain = [{"a": [1], "id": 1}] + [{"a": [{"ref": item}], "id": item + 1} for item in range(1, length)]

    return {
        "o": [
            {"k": "arrays", "v": {"a": chain, "id": length + 1}},
            {"k": field, "v": {"ref": length}},
        ],
        "id": length + 2,
    }
