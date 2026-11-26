"""The coordinate map: output pixel -> source pixel, written the way a fragment shader is.

Per pixel, scalar float maths only (no array tricks), so a GLSL port is a transliteration.

Pipeline (every stage is continuous in every parameter):
  1. screen coords, in frame heights, y down        p = (pix + 0.5 - size/2) / H
  2. calm-zone mask m in [0,1] from a noisy superellipse in screen space (1 = calm)
  3. zoom about the fold centre, then domain warp by curl noise (weakened by m)
  4. polar fold with a soft triangle wave; a fractional N squeezes one extra wedge into a
     thin sector (wedge_x), so there is one map, no crossfade and no ghosting
  5. per-wedge drift (rotation, scale, hue) from noise sampled on a circle of the *unfolded*
     angle: continuous everywhere, but no two wedges are identical
  6. source transform and conversion to source pixels

Output channels per pixel: u v - - - m hue m_tone   (source pixel x, y; pattern calm mask; hue shift in
radians; tone-zone mask, equal to m unless safe.tone_area is set; the dashes are unused)
"""

import math

from numba import njit, prange

from . import params as pm
from .noise import fbm3

TAU = 2.0 * math.pi
DEG = math.pi / 180.0


@njit(cache=True)
def smoothstep(a, b, x):
    t = min(max((x - a) / (b - a), 0.0), 1.0)
    return t * t * (3.0 - 2.0 * t)


@njit(cache=True)
def wedge_x(theta, seam, n):
    """Pattern phase around the circle, in half-periods, for a real number of wedges n = k + f.

    k full wedges of angular width 2*pi/n, plus one nascent wedge squeezed into a sector of
    width f * 2*pi/n starting at `seam`, where the pattern runs f**-1 times denser. The phase
    is monotone and gains exactly k+1 periods round the circle, so the folded picture closes
    with no seam and no blending of two images: lines stay crisp, only the density changes.
    At f=0 the sector has no width and this is the plain k-wedge kaleidoscope; at f=1 the
    squeeze is gone and it is the plain (k+1)-wedge one.
    """
    k = math.floor(n)
    f = n - k
    w = TAU / n
    wn = max(f * w, 1e-6)
    t = (theta - seam) % TAU  # the sector starts at the seam, so the phase origin never moves with f
    psi = t / w
    if t < wn:
        psi += (1.0 - f) * smoothstep(0.0, 1.0, t / wn)
    else:
        psi += 1.0 - f
    return 2.0 * psi


@njit(cache=True)
def fold_angle(x, n, soft):
    """Folded angle in [0, pi/n] from the phase x: a triangle wave with period 2 in x.

    `soft` rounds both the crease at 0 and the one at pi/n, so mirror lines are not razor
    sharp. At soft=0 this is the plain mirror fold.
    """
    alpha = math.pi / n
    c = 1.0 - soft * soft  # asin is square-root steep near 1, so square soft to keep the response linear
    s = math.asin(min(1.0, max(-1.0, c * math.sin(0.5 * math.pi * x)))) / math.asin(c)  # signed, rounded peaks
    k = soft / 3.0
    a = (math.sqrt(s * s + k * k) - k) / (math.sqrt(1.0 + k * k) - k)
    return alpha * a


@njit(cache=True)
def curl_fbm(x, y, z, octaves, seed):
    """Divergence-free 2D vector from fBm: it swirls the image instead of smearing it."""
    e = 0.02
    dy = fbm3(x, y + e, z, octaves, seed) - fbm3(x, y - e, z, octaves, seed)
    dx = fbm3(x + e, y, z, octaves, seed) - fbm3(x - e, y, z, octaves, seed)
    return dy / (2.0 * e), -dx / (2.0 * e)


@njit(cache=True)
def box_d(px, py, cx, cy, hw, hh, P, seed):
    """Distance-like value from a zone box: 1 on its (noisy) edge, <1 inside, >1 outside."""
    qx = (px - cx) / hw
    qy = (py - cy) / hh
    n = P[pm.I_SAFE_POWER]
    d = (abs(qx) ** n + abs(qy) ** n) ** (1.0 / n)
    f = P[pm.I_SAFE_WOBFREQ]
    return d + P[pm.I_SAFE_WOBBLE] * fbm3(px * f, py * f, 11.3 + 0.2 * P[pm.I_TIME], 2.0, seed + 101)


@njit(cache=True)
def calm_mask(d, P):
    """1 inside the noisy rounded rectangle, 0 well outside, smooth between."""
    if P[pm.I_SAFE_ON] < 0.5:
        return 0.0
    fe = P[pm.I_SAFE_FEATHER]
    return 1.0 - smoothstep(1.0 - fe, 1.0 + fe, d)


@njit(cache=True)
def to_source(qx, qy, P, src_w, src_h):
    s = P[pm.I_SRC_SCALE]
    sx = qx * s
    sy = qy * s
    r = P[pm.I_SRC_ROT] * DEG
    cr = math.cos(r)
    sr = math.sin(r)
    ux = cr * sx - sr * sy + P[pm.I_SRC_OX] + P[pm.I_SRC_CX]
    uy = sr * sx + cr * sy + P[pm.I_SRC_OY] + P[pm.I_SRC_CY]
    return ux * src_h + 0.5 * src_w, uy * src_h + 0.5 * src_h


@njit(parallel=True, cache=True)
def build_maps(width, height, P, seed, src_w, src_h, out):
    for row in prange(height):
        for col in range(width):
            px = (col + 0.5 - 0.5 * width) / height
            py = (row + 0.5 - 0.5 * height) / height
            on = P[pm.I_SAFE_ON] > 0.5
            dbox = box_d(px, py, P[pm.I_SAFE_CX], P[pm.I_SAFE_CY], P[pm.I_SAFE_HW], P[pm.I_SAFE_HH], P, seed) if on else 2.0
            m = calm_mask(dbox, P)
            # the tone zone (where the slide look dims) can differ from the pattern zone; by default they are the same
            if P[pm.I_SAFE_TON] > 0.5:
                dtone = box_d(px, py, P[pm.I_SAFE_TCX], P[pm.I_SAFE_TCY], P[pm.I_SAFE_THW], P[pm.I_SAFE_THH], P, seed)
                m_tone = 1.0 - smoothstep(1.0 - P[pm.I_SAFE_FEATHER], 1.0 + P[pm.I_SAFE_FEATHER], dtone)
            else:
                m_tone = 0.0
            frame = P[pm.I_FOLD_MODE] > 0.5
            zk = P[pm.I_CALM_ZOOM] * m

            n = P[pm.I_FOLD_N]
            phi = P[pm.I_FOLD_ROT] * DEG
            soft = min(max(P[pm.I_FOLD_SOFT], 0.0), 0.9)
            z = P[pm.I_TIME] * P[pm.I_WARP_SPEED] + 3.7
            wf = P[pm.I_WARP_FREQ]
            # warp.amp is bendiness (how far lines tilt), warp.freq is the size of the bends:
            # the displacement is amp/freq, so changing freq does not change how wavy it looks.
            wamp = P[pm.I_WARP_AMP] * 0.01 / max(P[pm.I_WARP_FREQ], 1e-3) * (1.0 - P[pm.I_CALM_WARP] * m)

            if frame:
                # symmetry around the zone: polar coords in box-normalised space
                wx, wy = curl_fbm(px * wf + 7.1, py * wf + 2.9, z, P[pm.I_WARP_OCT], seed)
                bx = (px + wamp * wx - P[pm.I_SAFE_CX]) / P[pm.I_SAFE_HW]
                by = (py + wamp * wy - P[pm.I_SAFE_CY]) / P[pm.I_SAFE_HH]
                theta = math.atan2(by, bx)
                hw = P[pm.I_SAFE_HW]
                hh = P[pm.I_SAFE_HH]
                r_edge = math.sqrt((hw * math.cos(theta)) ** 2 + (hh * math.sin(theta)) ** 2)
                perim = 4.0 * (hw + hh)
                core_r = dbox
                plx = (px - P[pm.I_SAFE_CX]) * (1.0 - zk)
                ply = (py - P[pm.I_SAFE_CY]) * (1.0 - zk)
            else:
                cx = P[pm.I_FOLD_CX]
                cy = P[pm.I_FOLD_CY]
                zoom = math.exp(-P[pm.I_VIEW_LOGZOOM])
                dx = (px - cx) * zoom
                dy = (py - cy) * zoom
                wx, wy = curl_fbm(dx * wf + 7.1, dy * wf + 2.9, z, P[pm.I_WARP_OCT], seed)
                dx += wamp * wx
                dy += wamp * wy
                r = math.sqrt(dx * dx + dy * dy)
                theta = math.atan2(dy, dx)
                core_r = r
                plx = dx
                ply = dy

            # per-wedge drift: noise on a circle in theta, so it is periodic with no seam
            rho = max(n / TAU * P[pm.I_WEDGE_FREQ], 1e-3)
            gx = math.cos(theta) * rho
            gy = math.sin(theta) * rho
            gz = P[pm.I_TIME] * P[pm.I_WARP_SPEED] * 0.5
            g1 = fbm3(gx, gy, gz + 0.0, 2.0, seed + 211)
            g2 = fbm3(gx, gy, gz + 17.1, 2.0, seed + 223)
            g3 = fbm3(gx, gy, gz + 31.7, 2.0, seed + 227)
            g4 = fbm3(gx, gy, gz + 43.3, 2.0, seed + 229)
            g5 = fbm3(gx, gy, gz + 57.9, 2.0, seed + 233)
            wk = 1.0 - P[pm.I_CALM_WEDGE] * m
            rot_d = P[pm.I_WEDGE_ROT] * DEG * g1 * wk
            scl_d = math.exp(P[pm.I_WEDGE_SCALE] * g2 * wk)
            hue = P[pm.I_WEDGE_HUE] * DEG * g3 * wk
            shx = P[pm.I_WEDGE_SHIFT] * g4 * wk
            shy = P[pm.I_WEDGE_SHIFT] * g5 * wk

            # core disc: irregular edge (noise on a circle in theta), coordinates blended with the
            # unfolded view, so the map stays continuous and nothing pinches at the centre
            rc = P[pm.I_CORE_RADIUS] * (1.0 + P[pm.I_CORE_WOBBLE] * fbm3(math.cos(theta) * 1.3, math.sin(theta) * 1.3, 5.5, 2.0, seed + 307))
            fd = P[pm.I_CORE_FEATHER]
            cm = 0.0
            if rc > 1e-6:
                cm = 1.0 - smoothstep(rc * (1.0 - fd), rc * (1.0 + fd), core_r)

            x = wedge_x(theta, P[pm.I_FOLD_SEAM] * DEG, n) + phi * n / math.pi
            a_f = fold_angle(x, n, soft)

            if frame:
                s_out = (dbox - 1.0) * r_edge * scl_d * (1.0 - zk)
                qx = (a_f + rot_d) / (math.pi / n) * (perim / (2.0 * n)) * (1.0 - zk) + shx
                ua, va = to_source(qx, s_out + shy, P, src_w, src_h)
            else:
                rr = r * scl_d * (1.0 - zk)
                ua, va = to_source(rr * math.cos(a_f + rot_d) + shx, rr * math.sin(a_f + rot_d) + shy, P, src_w, src_h)

            if cm > 0.0:
                up, vp = to_source(plx * P[pm.I_CORE_SCALE], ply * P[pm.I_CORE_SCALE], P, src_w, src_h)
                ua += cm * (up - ua)
                va += cm * (vp - va)

            out[row, col, 0] = ua
            out[row, col, 1] = va
            out[row, col, 2] = ua
            out[row, col, 3] = va
            out[row, col, 4] = 0.0  # weight of the second map: unused now that fractional n is one map
            out[row, col, 5] = m
            out[row, col, 6] = hue
            out[row, col, 7] = m_tone
