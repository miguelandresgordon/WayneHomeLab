"""Deterministic scanner for personal data that must never be published (DDR-002).

Conservative on purpose: checksums (IBAN mod-97, DNI/NIE letter) keep false positives low,
and ``allow: [kind]`` in a note's front matter suppresses a known, intended match.
"""

from __future__ import annotations

import re

KINDS = ("email", "phone", "iban", "dni", "address", "plate")

_EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
_PHONE = re.compile(r"(?<![\w@+])(\+34[\s.-]?)?((?:\d[\s.-]?){8}\d)(?![\d])")
_IBAN = re.compile(r"\b([A-Z]{2}\d{2}(?:[ ]?[A-Z0-9]{4}){3,7}(?:[ ]?[A-Z0-9]{1,3})?)\b")
_DNI = re.compile(r"\b(\d{8})[- ]?([A-Z])\b")
_NIE = re.compile(r"\b([XYZ])[- ]?(\d{7})[- ]?([A-Z])\b")
_ADDRESS = re.compile(
    r"\b(?:calle|c/|avda\.?|avenida|plaza|pza\.?|paseo|ronda|camino|carretera|glorieta|travesía)"
    r"\s+(?:[^\W\d_]+\.?\s+){1,4},?\s*(?:n[º°o]\.?\s*)?\d{1,4}\b",
    re.IGNORECASE,
)
_PLATE = re.compile(r"\b\d{4}[\s-]?[BCDFGHJKLMNPRSTVWXYZ]{3}\b")
_DNI_LETTERS = "TRWAGMYFPDXBNJZSQVHLCKE"


def _iban_ok(raw: str) -> bool:
    s = raw.replace(" ", "")
    if not 15 <= len(s) <= 34:
        return False
    rotated = s[4:] + s[:4]
    digits = "".join(str(int(c, 36)) for c in rotated)
    return int(digits) % 97 == 1


def scan(text: str) -> set[str]:
    found: set[str] = set()
    if _EMAIL.search(text):
        found.add("email")
    for m in _PHONE.finditer(text):
        if re.sub(r"\D", "", m.group(2))[0] in "6789":
            found.add("phone")
    if any(_iban_ok(m.group(1)) for m in _IBAN.finditer(text)):
        found.add("iban")
    if any(_DNI_LETTERS[int(n) % 23] == letter for n, letter in _DNI.findall(text)):
        found.add("dni")
    if any(
        _DNI_LETTERS[int("XYZ".index(p) * 10**7 + int(n)) % 23] == letter
        for p, n, letter in _NIE.findall(text)
    ):
        found.add("dni")
    if _ADDRESS.search(text):
        found.add("address")
    if _PLATE.search(text):
        found.add("plate")
    return found
