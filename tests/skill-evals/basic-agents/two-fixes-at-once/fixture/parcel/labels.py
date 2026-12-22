"""Address lines for parcel labels."""


def address_line(suburb: str, state: str, postcode: str) -> str:
    return f"{suburb.upper()} {state.upper()} {int(postcode)}"


def weight_line(grams: int) -> str:
    return f"{grams:d} g"
