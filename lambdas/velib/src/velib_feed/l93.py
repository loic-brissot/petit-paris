"""WGS84 → Lambert-93 (EPSG:2154) → world metres, closed form, stdlib only.

Lambert Conformal Conic, 2 standard parallels, GRS80 ellipsoid. RGF93 and WGS84 are treated as
identical (as pyproj does for EPSG:4326 → 2154). Checked against pyproj in tests (< 1 mm).
"""

import math

CITY_ORIGIN = (652_000.0, 6_862_000.0)  # must match pipeline/src/petit_paris/geo.py

_A = 6_378_137.0
_F = 1 / 298.257222101
_E = math.sqrt(2 * _F - _F * _F)
_LON0 = math.radians(3.0)
_X0, _Y0 = 700_000.0, 6_600_000.0


def _m(phi: float) -> float:
    return math.cos(phi) / math.sqrt(1 - (_E * math.sin(phi)) ** 2)


def _t(phi: float) -> float:
    es = _E * math.sin(phi)
    return math.tan(math.pi / 4 - phi / 2) / ((1 - es) / (1 + es)) ** (_E / 2)


_P1, _P2, _P0 = math.radians(49.0), math.radians(44.0), math.radians(46.5)
_N = (math.log(_m(_P1)) - math.log(_m(_P2))) / (math.log(_t(_P1)) - math.log(_t(_P2)))
_AF = _A * _m(_P1) / (_N * _t(_P1) ** _N)
_RHO0 = _AF * _t(_P0) ** _N


def wgs84_to_l93(lon: float, lat: float) -> tuple[float, float]:
    rho = _AF * _t(math.radians(lat)) ** _N
    theta = _N * (math.radians(lon) - _LON0)
    return _X0 + rho * math.sin(theta), _Y0 + _RHO0 - rho * math.cos(theta)


def wgs84_to_world(lon: float, lat: float) -> tuple[float, float]:
    x, y = wgs84_to_l93(lon, lat)
    return x - CITY_ORIGIN[0], y - CITY_ORIGIN[1]
