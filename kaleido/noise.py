"""3D simplex noise and fBm, hand-written with an integer hash.

No permutation table and no library: the same hash and gradient set can be written in GLSL
unchanged, so the CPU and GPU renderers can produce the same noise field. Time is just the
third coordinate, and the seed only offsets the domain, so nothing is ever reseeded.
"""

import numpy as np
from numba import njit

_G = np.array(
    [
        [1, 1, 0], [-1, 1, 0], [1, -1, 0], [-1, -1, 0],
        [1, 0, 1], [-1, 0, 1], [1, 0, -1], [-1, 0, -1],
        [0, 1, 1], [0, -1, 1], [0, 1, -1], [0, -1, -1],
    ],
    dtype=np.float64,
)


@njit(cache=True)
def _hash(i, j, k, seed):
    h = (i * 374761393 + j * 668265263 + k * 1274126177 + seed * 2147483647) & 0xFFFFFFFF
    h = ((h ^ (h >> 13)) * 1274126177) & 0xFFFFFFFF
    h = h ^ (h >> 16)
    return h % 12


@njit(cache=True)
def _corner(x, y, z, i, j, k, seed):
    t = 0.6 - x * x - y * y - z * z
    if t <= 0.0:
        return 0.0
    g = _hash(i, j, k, seed)
    t *= t
    return t * t * (_G[g, 0] * x + _G[g, 1] * y + _G[g, 2] * z)


@njit(cache=True)
def simplex3(x, y, z, seed):
    """Simplex noise, roughly in [-1, 1]."""
    s = (x + y + z) * (1.0 / 3.0)
    i = int(np.floor(x + s))
    j = int(np.floor(y + s))
    k = int(np.floor(z + s))
    t = (i + j + k) * (1.0 / 6.0)
    x0 = x - (i - t)
    y0 = y - (j - t)
    z0 = z - (k - t)
    if x0 >= y0:
        if y0 >= z0:
            i1, j1, k1, i2, j2, k2 = 1, 0, 0, 1, 1, 0
        elif x0 >= z0:
            i1, j1, k1, i2, j2, k2 = 1, 0, 0, 1, 0, 1
        else:
            i1, j1, k1, i2, j2, k2 = 0, 0, 1, 1, 0, 1
    else:
        if y0 < z0:
            i1, j1, k1, i2, j2, k2 = 0, 0, 1, 0, 1, 1
        elif x0 < z0:
            i1, j1, k1, i2, j2, k2 = 0, 1, 0, 0, 1, 1
        else:
            i1, j1, k1, i2, j2, k2 = 0, 1, 0, 1, 1, 0
    g3 = 1.0 / 6.0
    n = _corner(x0, y0, z0, i, j, k, seed)
    n += _corner(x0 - i1 + g3, y0 - j1 + g3, z0 - k1 + g3, i + i1, j + j1, k + k1, seed)
    n += _corner(x0 - i2 + 2 * g3, y0 - j2 + 2 * g3, z0 - k2 + 2 * g3, i + i2, j + j2, k + k2, seed)
    n += _corner(x0 - 1.0 + 3 * g3, y0 - 1.0 + 3 * g3, z0 - 1.0 + 3 * g3, i + 1, j + 1, k + 1, seed)
    return 32.0 * n


@njit(cache=True)
def fbm3(x, y, z, octaves, seed):
    """Fractal sum, normalised to roughly [-1, 1]. `octaves` may be fractional: the last
    octave fades in, so changing it is continuous."""
    total = 0.0
    norm = 0.0
    amp = 1.0
    f = 1.0
    n = int(np.ceil(octaves))
    for o in range(n):
        w = min(1.0, octaves - o)
        total += w * amp * simplex3(x * f, y * f, z * f, seed + o)
        norm += w * amp
        amp *= 0.5
        f *= 2.0
    return total / max(norm, 1e-9)
