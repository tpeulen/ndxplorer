"""Detector names ``emission|excitation``, as ndX reads them in column names.

A detector is named by the colour it detects and the colour that excited it:
``G|G`` (donor), ``R|G`` (FRET acceptor), ``R|R`` (acceptor directly excited,
PIE/ALEX), ``B|B`` for blue; the colours are ``B``, ``G``, ``Y``, ``R`` in
wavelength order. Burst tables say ``Number of Photons (G|G)``,
``G|G Count Rate (KHz)``, ``Tau (R|R)``.

ndX does not import ChiSurf; the reference vocabulary is
``chisurf.core.fluorescence.detector_names``. Nothing here imports Qt.

The ``|`` of a detector name is not the unit separator of a column name
(``Tau | ns``, ``S prompt G|G (kHz) | 0:2048``): :func:`left_of_pipe` keeps
a detector name whole. A range is written ``a:b``.

:func:`current_name` is the one read-side rename of a table written before
these names (``Tau (green)``, ``S prompt green (kHz) | 0-2048``): the loader
(:func:`ndxplorer.io.loading.read`) applies it to every column, so nothing
past it sees a retired spelling.
"""
from __future__ import annotations

import functools
import re

__all__ = ["DONOR", "ACCEPTOR", "ACCEPTOR_DIRECT", "BLUE", "TWO_COLOUR", "LEGACY", "canonical",
           "spellings", "to_names", "left_of_pipe", "range_colon", "current_name"]

DONOR = "G|G"
ACCEPTOR = "R|G"
ACCEPTOR_DIRECT = "R|R"
BLUE = "B|B"
#: The detectors of a two-colour PIE / ALEX setup, in their usual order.
TWO_COLOUR = (DONOR, ACCEPTOR, ACCEPTOR_DIRECT)

#: The historic detector names, for data written before the names existed
#: (a ``.pto`` whose background table says ``green``).
LEGACY = {"green": DONOR, "red": ACCEPTOR, "yellow": ACCEPTOR_DIRECT, "blue": BLUE}


def canonical(detector) -> str:
    """*detector* as a name: ``g|g`` -> ``G|G``, a historic ``green`` -> ``G|G``; another
    name is returned stripped, as it is."""
    text = str(detector).strip()
    return LEGACY.get(text.lower()) or (text.upper() if _DETECTOR.fullmatch(text) else text)


def spellings(detector) -> list:
    """*detector*'s name, then its historic name if it has one (``["G|G", "green"]``)."""
    name = canonical(detector)
    old = next((k for k, v in LEGACY.items() if v == name), None)
    return [name] + ([old] if old else [])


def to_names(column) -> str:
    """A column name of a table written before the detector names, under the names:
    ``Number of Photons (green)`` -> ``Number of Photons (G|G)``, ``Green Count Rate (KHz)``
    -> ``G|G Count Rate (KHz)``, ``S prompt green (kHz)`` -> ``S_G|G (kHz)``.
    A name without a historic detector comes back as it is.

    Used only to *match* (a shipped equation or default axis naming ``Tau (G|G)``
    finds a legacy ``.bur`` table's ``Tau (green)``); ndX shows columns as the
    table spells them.
    """
    return _to_names(str(column))


@functools.lru_cache(maxsize=8192)
def _to_names(out: str) -> str:
    """:func:`to_names` of a string, remembered: validating the equation table asks for
    the same hundred names once per equation (11 000 calls when a window opens)."""
    for old, new in LEGACY.items():
        out = re.sub(rf"\({old}\)", f"({new})", out, flags=re.IGNORECASE)
        out = re.sub(rf"^{old}(?= )", new, out, flags=re.IGNORECASE)
        out = re.sub(rf"(?<= ){old}(?= )", new, out)
    # Simplify prompt / delayed naming for active excitation gates only (not for windowed columns with a range pipe):
    if _DETECTOR.sub("", out).find("|") < 0:
        out = re.sub(r"\bS\s+prompt\s+([BGbg]\|[BGbg]|[RYry]\|[BGbg])", r"S_\1", out, flags=re.IGNORECASE)
        out = re.sub(r"\bS\s+delayed\s+([RYry]\|[RYry])", r"S_\1", out, flags=re.IGNORECASE)
        out = re.sub(r"^(S_[BGYRbgyr]\|[BGYRbgyr])\s*\(kHz\)", r"\1", out, flags=re.IGNORECASE)
    # Strip (PIE) and (ALEX) qualifiers so axes and equations resolve to canonical names
    out = re.sub(r"\s*\(PIE\b,?\s*([^)]+)\)", r"(\1)", out, flags=re.IGNORECASE)
    out = re.sub(r"\s*\(ALEX\b,?\s*([^)]+)\)", r"(\1)", out, flags=re.IGNORECASE)
    out = re.sub(r"\s*\((?:PIE|ALEX)\)", "", out, flags=re.IGNORECASE)
    return out


#: A detector name inside a column name (not a letter before or after it).
_DETECTOR = re.compile(r"(?<![A-Za-z0-9])[BGYRbgyr]\|[BGYRbgyr](?![A-Za-z0-9])")


def left_of_pipe(name) -> str:
    """The part of *name* before its first ``|`` that is not inside a detector name.

    ``"Tau | ns"`` -> ``"Tau"``; ``"Number of Photons (G|G)"`` stays whole;
    ``"S_G|G (kHz) | 0:2048"`` -> ``"S_G|G (kHz)"``.
    """
    text = str(name)
    masked = _DETECTOR.sub(lambda m: m.group(0).replace("|", "\0"), text)
    at = masked.find("|")
    return (text if at < 0 else text[:at]).strip()


#: A column's trailing range written ``a-b`` / ``a–b`` (``| 0-2048``).
_RANGE = re.compile(r"(\|\s*)(\d+)\s*[-–]\s*(\d+)\s*$")


def range_colon(column) -> str:
    """*column* with its trailing range written ``a:b``: ``S_G|G (kHz) | 0-2048`` ->
    ``S_G|G (kHz) | 0:2048``. A name without one comes back as it is."""
    return _RANGE.sub(lambda m: f"{m.group(1)}{m.group(2)}:{m.group(3)}", str(column))


def current_name(column) -> str:
    """*column* as it is named now: detectors ``emission|excitation`` (:func:`to_names`)
    and a range ``a:b`` (:func:`range_colon`). The read-side rename of older tables."""
    return range_colon(to_names(column))
