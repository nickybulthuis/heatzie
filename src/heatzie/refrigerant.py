"""Saturation temperature of a refrigerant from its pressure.

With the condensing and evaporating pressure the pump measures, the saturation
temperatures give the real superheat (suction gas above evaporating temperature)
and subcooling (condensing temperature above the liquid line). Tables hold the
dew-point pressure in bar absolute per 5 K (CoolProp); between rows the
temperature is interpolated, which is well within a tenth of a kelvin.
"""

from __future__ import annotations

import numpy as np

ATMOSPHERE_BAR = 1.01325

# Saturation (dew) pressure in bar absolute, from -40 to 70 °C in steps of 5 K.
_TEMPS = np.arange(-40.0, 75.0, 5.0)
TABLES: dict[str, np.ndarray] = {
    "R290": np.array(
        [1.111, 1.372, 1.678, 2.034, 2.445, 2.916, 3.453, 4.060, 4.745, 5.511, 6.366, 7.315, 8.365, 9.521, 10.790,
         12.179, 13.694, 15.343, 17.133, 19.072, 21.168, 23.430, 25.868]
    ),
}  # fmt: skip


def saturation_temp(refrigerant: str, bar: float | np.ndarray, gauge: bool) -> float | np.ndarray | None:
    """Saturation temperature in °C at ``bar`` (overpressure when ``gauge``); NaN outside the table."""
    table = TABLES.get(refrigerant)
    if table is None:
        return None
    absolute = np.asarray(bar, dtype=float) + (ATMOSPHERE_BAR if gauge else 0.0)
    out = np.interp(absolute, table, _TEMPS, left=np.nan, right=np.nan)
    return float(out) if np.ndim(out) == 0 else out


def saturation_pressure(refrigerant: str, temp: float, gauge: bool) -> float | None:
    """The inverse: pressure in bar (overpressure when ``gauge``) at saturation temperature ``temp`` °C."""
    table = TABLES.get(refrigerant)
    if table is None:
        return None
    return float(np.interp(temp, _TEMPS, table)) - (ATMOSPHERE_BAR if gauge else 0.0)
