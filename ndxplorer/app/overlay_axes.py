"""Map an overlay provider's quantity names to the table's actual columns.

Aliases distinguish fluorescence-weighted (tau_f) from species-weighted
(tau_x) lifetimes. Uncorrected proximity ratios are not aliases of e_fret.
Names are matched exactly, ignoring case, never by substring; a legacy
table's ``Tau (green)`` matches ``Tau (G|G)``.
"""
from __future__ import annotations

from typing import Mapping, Optional, Sequence

from ..core.detector_names import to_names

AXIS_ALIASES = {
    "tau_f": ("tau_f (ns)", "Tau (G|G)", "TauD(A)", "<tauD(A)>f"),
    "tau_x": ("tau_x (ns)", "<tauD(A)>x"),
    "e_fret": ("E", "FRET efficiency", "FRET efficiency (corrected)"),
}


def resolve_axis(names: Sequence[str], quantity: str,
                 computed: Optional[Mapping[str, Sequence[str]]] = None) -> Optional[str]:
    """Return an exact column or its unique declared alias, else ``None``.

    *computed* are the columns nDXplorer's equations made, with the names each reads. One of
    them is taken only when the table itself has no alias: a table with an ``E`` column also gets
    a ``FRET efficiency`` computed from it, which does not make the efficiency ambiguous. And it
    is taken only when it is one: the ``FRET efficiency`` of a table that has nothing but
    proximity ratios is that ratio under another name.
    """
    computed = computed or {}
    if quantity in names:
        return quantity
    wanted = quantity.casefold()
    exact = [name for name in names if name.casefold() == wanted]
    if exact:
        return exact[0] if len(exact) == 1 else None
    aliases = {to_names(name).casefold() for name in AXIS_ALIASES.get(wanted, ())}
    matches = [name for name in names if to_names(name).casefold() in aliases]
    own = [name for name in matches if name not in computed]
    matches = own or [name for name in matches if tuple(computed[name]) != ("Proximity ratio",)]
    return matches[0] if len(matches) == 1 else None
