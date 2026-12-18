"""Opaque reservation references. Keep these as text to preserve leading zeroes."""
import re
import secrets


def valid_reference(reference) -> bool:
    return isinstance(reference, str) and re.fullmatch(r"[0-9]{10}", reference) is not None


def generate_reference() -> str:
    return f"{secrets.randbelow(10**10):010d}"
