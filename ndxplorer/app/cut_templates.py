"""Predefined burst cut templates for ndXplorer.

Standardized filter selections for single-molecule FRET analysis:
- Clean FRET (combined: S, |Tg-Tr|, 2CDE, SVA, photons)
- S cut (stoichiometry gating 0.20 - 0.80)
- |Tg-Tr| cut (macrotime arrival offset / photobleaching reduction <= 0.5 ms)
- 2CDE cut (donor/acceptor photon distribution dynamics <= 20)
- SVA static cut (Stoichiometry Variance Analysis static bursts == 1)
- Donor-only (pure donor reference bursts S >= 0.85)
- Acceptor-only (pure acceptor reference bursts S <= 0.15)
"""

from __future__ import annotations

import logging
from typing import Any, Dict, List, Optional, Tuple

logger = logging.getLogger(__name__)


#: Predefined cut template specifications.
#: Each entry maps a template key to label, description, and list of gate specs.
#: Each gate spec defines:
#:   - aliases: list of candidate column names tried in order
#:   - lower: lower bound
#:   - upper: upper bound
#:   - default_name: fallback display name
CUT_TEMPLATES: Dict[str, Dict[str, Any]] = {
    "clean_fret": {
        "label": "Clean FRET (Combined)",
        "description": "Combined clean FRET selection: S (0.2-0.8), |Tg-Tr| <= 0.5 ms, 2CDE <= 20, SVA static == 1, N >= 30",
        "gates": [
            {
                "aliases": ["Stoichiometry", "S", "Stoichiometry (uncorrected)"],
                "lower": 0.20,
                "upper": 0.80,
                "name": "Stoichiometry",
            },
            {
                "aliases": ["|Tg-Tr| (ms)", "|TGX-TRR| (ms)", "Tg-Tr(ms)", "Tg-Tr (duration) (ms)"],
                "lower": 0.0,
                "upper": 0.50,
                "name": "|Tg-Tr| (ms)",
            },
            {
                "aliases": ["FRET-2CDE", "Burst 2CDE", "2CDE", "ALEX-2CDE"],
                "lower": -50.0,
                "upper": 20.0,
                "name": "FRET-2CDE",
            },
            {
                "aliases": ["SVA static", "SVA_static"],
                "lower": 0.90,
                "upper": 1.10,
                "name": "SVA static",
            },
            {
                "aliases": [
                    "Total Photons",
                    "Total Number of Photons",
                    "Number of Photons (all)",
                    "Number of Photons",
                ],
                "lower": 30.0,
                "upper": 1e7,
                "name": "Total Photons",
            },
        ],
    },
    "s_fret": {
        "label": "S (Stoichiometry 0.20 - 0.80)",
        "description": "Select FRET-labeled molecules with both donor and acceptor dyes (0.20 <= S <= 0.80).",
        "gates": [
            {
                "aliases": ["Stoichiometry", "S", "Stoichiometry (uncorrected)"],
                "lower": 0.20,
                "upper": 0.80,
                "name": "Stoichiometry",
            },
        ],
    },
    "s_d1a1": {
        "label": "D1A1 (1D:1A, S 0.40 - 0.65)",
        "description": "Select 1:1 donor-acceptor complexes (0.40 <= S <= 0.65; theoretical S = 0.50).",
        "gates": [
            {
                "aliases": ["Stoichiometry", "S", "Stoichiometry (uncorrected)"],
                "lower": 0.40,
                "upper": 0.65,
                "name": "Stoichiometry",
            },
        ],
    },
    "s_d1a2": {
        "label": "D1A2 (1D:2A, S 0.22 - 0.38)",
        "description": "Select 1 donor, 2 acceptor complexes (0.22 <= S <= 0.38; theoretical S = 0.33).",
        "gates": [
            {
                "aliases": ["Stoichiometry", "S", "Stoichiometry (uncorrected)"],
                "lower": 0.22,
                "upper": 0.38,
                "name": "Stoichiometry",
            },
        ],
    },
    "s_d2a1": {
        "label": "D2A1 (2D:1A, S 0.62 - 0.78)",
        "description": "Select 2 donor, 1 acceptor complexes (0.62 <= S <= 0.78; theoretical S = 0.67).",
        "gates": [
            {
                "aliases": ["Stoichiometry", "S", "Stoichiometry (uncorrected)"],
                "lower": 0.62,
                "upper": 0.78,
                "name": "Stoichiometry",
            },
        ],
    },
    "tg_tr": {
        "label": "|Tg - Tr| (Bleaching / Macrotime Offset <= 0.5 ms)",
        "description": "Eliminate photobleaching midway through burst by gating macrotime arrival difference |Tg - Tr| <= 0.50 ms.",
        "gates": [
            {
                "aliases": ["|Tg-Tr| (ms)", "|TGX-TRR| (ms)", "Tg-Tr(ms)", "Tg-Tr (duration) (ms)"],
                "lower": 0.0,
                "upper": 0.50,
                "name": "|Tg-Tr| (ms)",
            },
        ],
    },
    "cde": {
        "label": "2CDE (Photon Dynamics <= 20)",
        "description": "Filter dynamics and dye blinking using donor/acceptor ALEX-2CDE <= 20.",
        "gates": [
            {
                "aliases": ["FRET-2CDE", "Burst 2CDE", "2CDE", "ALEX-2CDE"],
                "lower": -50.0,
                "upper": 20.0,
                "name": "FRET-2CDE",
            },
        ],
    },
    "sva_static": {
        "label": "SVA Static (Stoichiometry Variance == 1)",
        "description": "Select bursts confirmed static by Stoichiometry Variance Analysis (SVA static == 1).",
        "gates": [
            {
                "aliases": ["SVA static", "SVA_static"],
                "lower": 0.90,
                "upper": 1.10,
                "name": "SVA static",
            },
        ],
    },
    "donor_only": {
        "label": "Donor-Only (S >= 0.85)",
        "description": "Select pure donor-only reference bursts (S >= 0.85) for leakage alpha calibration.",
        "gates": [
            {
                "aliases": ["Stoichiometry", "S", "Stoichiometry (uncorrected)"],
                "lower": 0.85,
                "upper": 1.20,
                "name": "Stoichiometry",
            },
        ],
    },
    "acceptor_only": {
        "label": "Acceptor-Only (S <= 0.15)",
        "description": "Select pure acceptor-only reference bursts (S <= 0.15) for direct excitation delta calibration.",
        "gates": [
            {
                "aliases": ["Stoichiometry", "S", "Stoichiometry (uncorrected)"],
                "lower": -0.20,
                "upper": 0.15,
                "name": "Stoichiometry",
            },
        ],
    },
}


def find_column(names: List[str], aliases: List[str]) -> Optional[Tuple[int, str]]:
    """Find the first matching column name (case-insensitive) in *names*."""
    name_map = {n.lower(): (i, n) for i, n in enumerate(names)}
    for alias in aliases:
        lower = alias.lower()
        if lower in name_map:
            return name_map[lower]
    # Substring fallback
    for alias in aliases:
        lower = alias.lower()
        for k, (i, original) in name_map.items():
            if lower in k or k in lower:
                return i, original
    return None


def apply_template(model: Any, template_key: str, *, clear_existing: bool = False) -> Tuple[int, List[str]]:
    """Apply a predefined cut template to *model.gates*.

    Parameters
    ----------
    model : ExplorerModel
        The loaded app model with `parameter_names` and `gates`.
    template_key : str
        Key in `CUT_TEMPLATES`.
    clear_existing : bool
        If True, clears existing gates before adding the template's gates.

    Returns
    -------
    tuple of (int, list of str)
        Number of added gates and their column names.
    """
    if template_key not in CUT_TEMPLATES:
        logger.warning("Unknown cut template: %s", template_key)
        return 0, []

    if not getattr(model, "has_data", False):
        logger.warning("Cannot apply cut template: model has no data")
        return 0, []

    # Ensure equations are computed so derived columns (|Tg-Tr|, Stoichiometry, etc.) exist
    if hasattr(model, "source") and hasattr(model.source, "compute_columns"):
        try:
            model.source.compute_columns(
                constants=model.manager.constants,
                equations=model.manager.equations,
            )
        except Exception as exc:
            logger.debug("compute_columns during template apply: %s", exc)

    if clear_existing:
        model.clear_gates()

    template = CUT_TEMPLATES[template_key]
    names = list(model.parameter_names)
    added = 0
    applied_cols: List[str] = []

    for spec in template["gates"]:
        match = find_column(names, spec["aliases"])
        if match is None:
            logger.debug("Column for gate %s not found in table", spec.get("name"))
            continue
        idx, col_name = match
        # Check if an identical interval gate is already present
        exists = any(
            g.name == col_name
            and abs(float(getattr(g, "lower", 0.0)) - float(spec["lower"])) < 1e-4
            and abs(float(getattr(g, "upper", 0.0)) - float(spec["upper"])) < 1e-4
            for g in model.gates
        )
        if exists:
            continue
        model.gates.add_interval(idx, col_name, spec["lower"], spec["upper"])
        added += 1
        applied_cols.append(col_name)

    if added > 0:
        model.invalidate()

    return added, applied_cols
