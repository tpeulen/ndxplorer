"""Global parameter registry for ndX and FRET calibration.

Centralizes parameter metadata:
- Canonical name & display label
- Category / group (e.g., FRET Corrections, Background Rates, Physical Constants, Optics & Instrument, Phasor & IRF, Custom Parameters)
- Physical description & equation role
- Physical units
- Default value, step size for interactive live adjustments, bounds
"""

from __future__ import annotations

from dataclasses import dataclass
import math
import re
from typing import Dict, List, Optional, Sequence, Tuple


@dataclass(frozen=True)
class ParameterInfo:
    """Metadata describing a parameter or constant."""
    name: str
    label: str
    group: str
    description: str
    unit: str = "unitless"
    default: float = 0.0
    step: float = 0.01
    lb: float = float("-inf")
    ub: float = float("inf")

    @property
    def tooltip(self) -> str:
        """Formatted tooltip for display in tables and popups."""
        lines = [f"{self.name}"]
        if self.label and self.label != self.name:
            lines[0] += f" ({self.label})"
        lines.append(f"Group: {self.group}")
        if self.unit and self.unit != "unitless":
            lines.append(f"Unit: {self.unit}")
        if self.description:
            lines.append(self.description)
        return "\n".join(lines)


PARAMETER_GROUPS = [
    "FRET Corrections",
    "Background Rates",
    "Optics & Instrument",
    "Physical Constants",
    "Phasor & IRF",
    "Custom Parameters",
]

_REGISTRY: Dict[str, ParameterInfo] = {
    # -- FRET Corrections ----------------------------------------------------
    "gG/gR": ParameterInfo(
        name="gG/gR",
        label="g_G / g_R",
        group="FRET Corrections",
        description="Relative detection efficiency of G|G over R|G. Relates raw burst intensities to accurate FRET efficiency and stoichiometry.",
        unit="unitless",
        default=2.0,
        step=0.05,
        lb=0.0,
        ub=float("inf"),
    ),
    "gamma": ParameterInfo(
        name="gamma",
        label="γ (gamma)",
        group="FRET Corrections",
        description="Detection efficiency and quantum yield correction factor: γ = (η_A · Φ_A) / (η_D · Φ_D). Normalizes donor and acceptor photon counts for accurate distance determination.",
        unit="unitless",
        default=1.0,
        step=0.05,
        lb=0.0,
        ub=float("inf"),
    ),
    "alpha": ParameterInfo(
        name="alpha",
        label="α (leakage)",
        group="FRET Corrections",
        description="Leakage of the donor's emission into R|G: α = R|G / G|G of donor-only bursts.",
        unit="unitless",
        default=0.05,
        step=0.005,
        lb=0.0,
        ub=1.0,
    ),
    "beta": ParameterInfo(
        name="beta",
        label="beta (direct excitation δ)",
        group="FRET Corrections",
        description="Direct excitation of the acceptor by the donor laser, δ in Hellenkamp et al. 2018: R|G / R|R of acceptor-only bursts. Not the excitation flux ratio, which is 1/r.",
        unit="unitless",
        default=0.05,
        step=0.005,
        lb=0.0,
        ub=1.0,
    ),
    "delta": ParameterInfo(
        name="delta",
        label="δ (direct excitation)",
        group="FRET Corrections",
        description="Direct excitation coefficient of the acceptor fluorophore by the donor excitation laser: δ = F_A|D(dir) / F_A|A.",
        unit="unitless",
        default=0.05,
        step=0.005,
        lb=0.0,
        ub=1.0,
    ),
    "r": ParameterInfo(
        name="r",
        label="r (1/β)",
        group="FRET Corrections",
        description="Inverse of the excitation flux ratio β in Hellenkamp et al. 2018: R|R is multiplied by r, so that a molecule with one donor and one acceptor has S = 0.5.",
        unit="unitless",
        default=1.0,
        step=0.01,
        lb=float("-inf"),
        ub=float("inf"),
    ),
    "PhiA": ParameterInfo(
        name="PhiA",
        label="Φ_A",
        group="FRET Corrections",
        description="Fluorescence quantum yield of the acceptor fluorophore. Used to calculate γ and Förster distance.",
        unit="unitless",
        default=0.32,
        step=0.01,
        lb=0.0,
        ub=1.0,
    ),
    "PhiD": ParameterInfo(
        name="PhiD",
        label="Φ_D",
        group="FRET Corrections",
        description="Fluorescence quantum yield of the donor fluorophore in the absence of acceptor. Used for static/dynamic FRET lines.",
        unit="unitless",
        default=0.80,
        step=0.01,
        lb=0.0,
        ub=1.0,
    ),
    "tauD0": ParameterInfo(
        name="tauD0",
        label="τ_D(0)",
        group="FRET Corrections",
        description="Unquenched donor fluorescence lifetime τ_D(0). Establishes the static FRET trajectory: E = 1 - τ_DA / τ_D(0).",
        unit="ns",
        default=4.0,
        step=0.05,
        lb=0.1,
        ub=20.0,
    ),
    "forster_radius": ParameterInfo(
        name="forster_radius",
        label="R_0",
        group="FRET Corrections",
        description="Characteristic Förster distance R_0 where FRET efficiency is 50%: E = 1 / (1 + (R / R_0)^6).",
        unit="Å",
        default=52.0,
        step=0.5,
        lb=5.0,
        ub=150.0,
    ),

    # -- Background Rates ----------------------------------------------------
    "Bg_G|G": ParameterInfo(
        name="Bg_G|G",
        label="Bg (G|G)",
        group="Background Rates",
        description="Background count rate during donor excitation in the donor detection channel (green-green).",
        unit="kHz",
        default=0.1,
        step=0.005,
        lb=0.0,
        ub=float("inf"),
    ),
    "Bg_R|G": ParameterInfo(
        name="Bg_R|G",
        label="Bg (R|G)",
        group="Background Rates",
        description="Background count rate during donor excitation in the acceptor detection channel (FRET channel).",
        unit="kHz",
        default=0.1,
        step=0.005,
        lb=0.0,
        ub=float("inf"),
    ),
    "Bg_R|R": ParameterInfo(
        name="Bg_R|R",
        label="Bg (R|R)",
        group="Background Rates",
        description="Background count rate during acceptor excitation in the acceptor detection channel (red-red).",
        unit="kHz",
        default=0.1,
        step=0.005,
        lb=0.0,
        ub=float("inf"),
    ),

    # -- Physical Constants --------------------------------------------------
    "T_K": ParameterInfo(
        name="T_K",
        label="T",
        group="Physical Constants",
        description="Absolute experimental temperature in Kelvin.",
        unit="K",
        default=293.15,
        step=1.0,
        lb=200.0,
        ub=400.0,
    ),
    "eta_Pa_s": ParameterInfo(
        name="eta_Pa_s",
        label="η",
        group="Physical Constants",
        description="Dynamic solvent viscosity in Pascal-seconds (water at 20°C is ~0.001 Pa·s).",
        unit="Pa·s",
        default=0.001,
        step=0.0001,
        lb=0.0,
        ub=float("inf"),
    ),
    "KB": ParameterInfo(
        name="KB",
        label="k_B",
        group="Physical Constants",
        description="Boltzmann constant (1.380649 × 10^-23 J/K).",
        unit="J/K",
        default=1.380649e-23,
        step=1e-25,
        lb=0.0,
        ub=float("inf"),
    ),

    # -- Optics & Instrument -------------------------------------------------
    "omega_r_um": ParameterInfo(
        name="omega_r_um",
        label="ω_r",
        group="Optics & Instrument",
        description="Lateral confocal beam waist radius (1/e^2 intensity radius) in micrometers.",
        unit="μm",
        default=0.35,
        step=0.02,
        lb=0.05,
        ub=10.0,
    ),
    "f_rep": ParameterInfo(
        name="f_rep",
        label="f_rep",
        group="Optics & Instrument",
        description="Pulsed laser repetition frequency in MHz.",
        unit="MHz",
        default=80.0,
        step=5.0,
        lb=1.0,
        ub=1000.0,
    ),
    "harmonic": ParameterInfo(
        name="harmonic",
        label="harmonic",
        group="Optics & Instrument",
        description="Phasor analysis harmonic multiplier (1 for fundamental frequency).",
        unit="unitless",
        default=1.0,
        step=1.0,
        lb=1.0,
        ub=20.0,
    ),

    # -- Phasor & IRF --------------------------------------------------------
    "g_irf": ParameterInfo(
        name="g_irf",
        label="g_irf",
        group="Phasor & IRF",
        description="Real component (cosine transform) of the instrument response function phasor.",
        unit="unitless",
        default=1.0,
        step=0.01,
        lb=-1.0,
        ub=1.0,
    ),
    "s_irf": ParameterInfo(
        name="s_irf",
        label="s_irf",
        group="Phasor & IRF",
        description="Imaginary component (sine transform) of the instrument response function phasor.",
        unit="unitless",
        default=0.0,
        step=0.01,
        lb=-1.0,
        ub=1.0,
    ),
}


def get_parameter_info(name: str) -> ParameterInfo:
    """Retrieve metadata for parameter *name*, constructing dynamic info if needed."""
    if name in _REGISTRY:
        return _REGISTRY[name]

    # Dynamic Background: Bg_<det>
    if name.startswith("Bg_"):
        det = name[3:]
        return ParameterInfo(
            name=name,
            label=f"Bg ({det})",
            group="Background Rates",
            description=f"Background count rate in channel {det}.",
            unit="kHz",
            default=0.1,
            step=0.005,
            lb=0.0,
            ub=float("inf"),
        )

    # Dynamic IRF Phasor: g_irf (<det>), s_irf (<det>)
    irf_match = re.match(r"^([gs]_irf)\s*\((.+)\)$", name)
    if irf_match:
        kind, det = irf_match.group(1), irf_match.group(2)
        coord = "Real" if kind.startswith("g") else "Imaginary"
        return ParameterInfo(
            name=name,
            label=f"{kind} ({det})",
            group="Phasor & IRF",
            description=f"{coord} component of the IRF phasor for channel {det}.",
            unit="unitless",
            default=1.0 if kind.startswith("g") else 0.0,
            step=0.01,
            lb=-1.0,
            ub=1.0,
        )

    # Fallback Custom Parameter
    return ParameterInfo(
        name=name,
        label=name,
        group="Custom Parameters",
        description=f"User-defined or plugin constant '{name}'.",
        unit="unitless",
        default=0.0,
        step=0.05,
        lb=float("-inf"),
        ub=float("inf"),
    )


def group_of_parameter(name: str) -> str:
    """The group name for parameter *name*."""
    return get_parameter_info(name).group


def step_of_parameter(name: str) -> float:
    """The step size for parameter *name*."""
    return get_parameter_info(name).step


def tooltip_of_parameter(name: str, custom_note: str = "") -> str:
    """Build a comprehensive tooltip combining registry info and any custom note."""
    info = get_parameter_info(name)
    parts = []
    if custom_note:
        parts.append(custom_note.strip())
    parts.append(f"Parameter: {info.name}" + (f" ({info.label})" if info.label != info.name else ""))
    parts.append(f"Group: {info.group}")
    if info.unit and info.unit != "unitless":
        parts.append(f"Unit: {info.unit}")
    if info.description:
        parts.append(info.description)
    return "\n".join(parts)


def all_groups() -> Sequence[str]:
    """The list of standard parameter group names in display order."""
    return tuple(PARAMETER_GROUPS)
