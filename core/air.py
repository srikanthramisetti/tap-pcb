"""ISA atmosphere, air properties and natural convection, valid down to vacuum."""
import numpy as np

from . import data

SIGMA = 5.670374419e-8  # W/m2K4, CODATA
KB = 1.380649e-23       # J/K, SI definition
G0 = 9.80665            # m/s2
R0 = 6356766.0          # m, effective earth radius, US Standard Atmosphere 1976 p. 4


def isa(alt_m):
    """Temperature (degC) and pressure (Pa) of the US Standard Atmosphere 1976 at a geometric altitude. The layers (Table 4) are in
    geopotential height, h = r0 z / (r0 + z). Above 84.852 km pressure decays with a 6 km scale height (an approximation)."""
    z = float(max(alt_m, -500.0))
    h = R0 * z / (R0 + z)
    layers = [(0, 288.15, -0.0065, 101325.0), (11000, 216.65, 0.0, 22632.06), (20000, 216.65, 0.001, 5474.889),
              (32000, 228.65, 0.0028, 868.0187), (47000, 270.65, 0.0, 110.9063), (51000, 270.65, -0.0028, 66.93887),
              (71000, 214.65, -0.002, 3.95642), (84852, 186.95, 0.0, 0.3734)]
    base, T0, lapse, p0 = next(l for l in reversed(layers) if h >= l[0] or l[0] == 0)
    dh = h - base
    T = T0 + lapse * dh
    if base == 84852:
        return T - 273.15, p0 * float(np.exp(-dh / 6000.0))
    if lapse:
        return T - 273.15, p0 * (T / T0) ** (-G0 / (287.05287 * lapse))
    return T - 273.15, p0 * float(np.exp(-G0 * dh / (287.05287 * T0)))


def properties(T_c):
    a = data("air")
    T = np.asarray(T_c, float) + 273.15
    return (np.interp(T, a["T"], a["k"]), np.interp(T, a["T"], a["mu"]), np.interp(T, a["T"], a["Pr"]), T)


def k_effective(k, T_k, p, gap):
    """Conductivity of a gas layer of thickness `gap` at pressure p with the temperature jump at both walls: k / (1 + 2 beta lam / gap),
    beta = (2 - a)/a * 2 g/(g + 1) / Pr with the accommodation coefficient a = 0.80 of nitrogen on steel (data/air.json)."""
    a = data("air")
    lam = KB * T_k / (np.sqrt(2) * np.pi * a["molecule_diameter"] ** 2 * max(p, 1e-9))
    return k / (1 + 2 * a["accommodation_beta"] * lam / np.maximum(gap, 1e-6))


def _rayleigh(T_surface, T_fluid, p, length, g):
    a = data("air")
    k, mu, Pr, T = properties((T_surface + T_fluid) / 2)
    rho = p / (a["R"] * T)
    return abs(g) / T * np.abs(T_surface - T_fluid) * length ** 3 * rho ** 2 * a["cp"] / (mu * k), k, Pr, T


def natural_h(T_surface, T_fluid, p, length, g=G0):
    """Churchill-Chu vertical plate coefficient, W/m2K. Arrays broadcast."""
    Ra, k, Pr, T = _rayleigh(np.asarray(T_surface, float), T_fluid, p, length, g)
    Nu = (0.825 + 0.387 * Ra ** (1 / 6) / (1 + (0.492 / Pr) ** (9 / 16)) ** (8 / 27)) ** 2
    return Nu * k_effective(k, T, p, length) / length


def natural_h_level(T_surface, T_fluid, p, a_over_p, width, up, g=G0):
    """Level plates (Lienhard, A Heat Transfer Textbook, 6th ed., section 8.4), W/m2K. up: +1 for a face that looks up, -1 down.
    Rising side (hot face up, cold face down): Raithby and Hollands, eqs. 8.37 and 8.35, whichever is larger, on area / perimeter.
    Trapped side (hot face down, cold face up): Fujii and Imura, eq. 8.38, on the narrower width. It is for a long strip; a disc
    (eq. 8.39) loses about 40 % more, so this side is on the warm side of the truth."""
    T_surface = np.asarray(T_surface, float)
    Ra, k, Pr, T = _rayleigh(T_surface, T_fluid, p, a_over_p, g)
    thin = np.maximum(0.560 * Ra ** 0.25 / (1 + (0.492 / Pr) ** (9 / 16)) ** (4 / 9), 1e-6)
    Nu = np.maximum(1.4 / np.log1p(1.4 / thin), 0.14 * Ra ** (1 / 3) * (1 + 0.0107 * Pr) / (1 + 0.01 * Pr))
    rising = Nu * k_effective(k, T, p, a_over_p) / a_over_p
    trapped = 0.58 * _rayleigh(T_surface, T_fluid, p, width, g)[0] ** 0.2 * k_effective(k, T, p, width) / width
    return np.where((T_surface - T_fluid) * up > 0, rising, trapped)
