"""Hexagonal bins for the ndX density display.

The lattice is computed in axis coordinates, so logarithmic axes are binned
in log space. The returned raster is display-only; gates remain in data units.
"""
from __future__ import annotations

import numpy as np


def _nearest_hex(x, y, nx, ny):
    """Nearest centre in a staggered grid; x and y are normalised to [0, 1]."""
    best_distance = np.full(np.shape(x), np.inf)
    best_row = np.zeros(np.shape(x), dtype=np.intp)
    best_col = np.zeros(np.shape(x), dtype=np.intp)
    # The third neighbouring row is required near staggered cell corners.
    row0 = np.rint(y * ny).astype(np.intp)
    for shift in (-1, 0, 1):
        row = np.clip(row0 + shift, 0, ny)
        offset = (row % 2) * 0.5
        col = np.clip(np.rint(x * nx - offset).astype(np.intp), 0, nx)
        dx = x * nx - (col + offset)
        dy = y * ny - row
        distance = dx * dx + dy * dy
        better = distance < best_distance
        best_distance = np.where(better, distance, best_distance)
        best_row = np.where(better, row, best_row)
        best_col = np.where(better, col, best_col)
    return best_row, best_col


def hexbin_raster(x, y, nx, ny, weights=None):
    """Bin normalised coordinates into a staggered lattice and rasterise it.

    Return ``(raster, cells)``. Pixels in the raster hold their hexagon's
    count or weight; ``cells.sum()`` equals the accepted weight or count.
    """
    nx, ny = max(1, int(nx)), max(1, int(ny))
    x, y = np.asarray(x, dtype=float), np.asarray(y, dtype=float)
    good = np.isfinite(x) & np.isfinite(y) & (x >= 0) & (x <= 1) & (y >= 0) & (y <= 1)
    w = None if weights is None else np.asarray(weights, dtype=float)
    if w is not None:
        good &= np.isfinite(w)
        w = w[good]
    rows, cols = _nearest_hex(x[good], y[good], nx, ny)
    cells = np.bincount(rows * (nx + 1) + cols, weights=w,
                        minlength=(nx + 1) * (ny + 1)).reshape(ny + 1, nx + 1)
    width, height = min(1024, max(32, nx * 8)), min(1024, max(32, ny * 8))
    yy, xx = np.meshgrid((np.arange(height) + 0.5) / height,
                         (np.arange(width) + 0.5) / width, indexing="ij")
    pixel_rows, pixel_cols = _nearest_hex(xx, yy, nx, ny)
    return cells[pixel_rows, pixel_cols], cells
