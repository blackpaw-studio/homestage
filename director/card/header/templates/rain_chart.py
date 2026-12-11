"""The rain template's intensity bands: names, colours and the chart's height scale."""

from __future__ import annotations

LIGHT_MM, HEAVY_MM, CHART_MAX_MM = 1.0, 4.0, 8.0  # mm/h: the band edges, and the chart's full height
CYAN, BLUE, INDIGO = "#3cd3fe", "#0091ff", "#6d7cff"  # iOS dark system colours: light, moderate, heavy
BAND_HUES = {"Light": CYAN, "Moderate": BLUE, "Heavy": INDIGO}


def band_name(mm: float) -> str:
    return "Heavy" if mm >= HEAVY_MM else "Moderate" if mm >= LIGHT_MM else "Light"


def band_height(mm: float) -> float:
    """Intensity → chart height (0–1), the three bands evenly stacked; past the top of the scale it stays put."""
    if mm <= 0:
        return 0.0
    if mm < LIGHT_MM:
        return mm / LIGHT_MM / 3
    if mm < HEAVY_MM:
        return (1 + (mm - LIGHT_MM) / (HEAVY_MM - LIGHT_MM)) / 3
    return (2 + min(1.0, (mm - HEAVY_MM) / (CHART_MAX_MM - HEAVY_MM))) / 3
