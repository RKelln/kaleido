"""A test card that makes the fold readable: every patch of it says where it came from.

    uv run python -m gpu.testcard -o docs/live/img/testcard.png     # 1920x1080

- a 16x9 grid of 120 px cells: hue goes round the colour wheel left to right, lightness goes dark (top) to
  light (bottom), and each cell is labelled with its column letter and row number (A1 top left ... P9
  bottom right). Text is asymmetric, so a mirrored wedge shows reversed letters.
- the centre: a black/white bullseye and a crosshair through the whole frame
- the corners: a white box with TL / TR / BL / BR and a bracket
- the middle of each edge: an arrow pointing outwards, labelled T / B / L / R
- both diagonals, thin, so straight lines show how much the warp bends them
"""

from __future__ import annotations

import argparse
import colorsys

import cv2
import numpy as np

COLS, ROWS = 16, 9
FONT = cv2.FONT_HERSHEY_DUPLEX


def _text(img, s, center, scale, color, thick, outline=None):
    (tw, th), base = cv2.getTextSize(s, FONT, scale, thick)
    org = (int(center[0] - tw / 2), int(center[1] + th / 2))
    if outline is not None:
        cv2.putText(img, s, org, FONT, scale, outline, thick + 4, cv2.LINE_AA)
    cv2.putText(img, s, org, FONT, scale, color, thick, cv2.LINE_AA)


def card(width: int = 1920, height: int = 1080) -> np.ndarray:
    """RGB uint8, top-down."""
    img = np.zeros((height, width, 3), np.uint8)
    cw, ch = width / COLS, height / ROWS
    k = height / 1080
    for r in range(ROWS):
        for c in range(COLS):
            light = 0.22 + 0.56 * r / (ROWS - 1)
            rgb = colorsys.hls_to_rgb(c / COLS, light, 0.85)
            x0, y0, x1, y1 = int(c * cw), int(r * ch), int((c + 1) * cw), int((r + 1) * ch)
            img[y0:y1, x0:x1] = [int(255 * v) for v in rgb]
            ink = (0, 0, 0) if light > 0.5 else (255, 255, 255)
            # label in the upper-left of the cell: its position inside the cell shows orientation too
            _text(img, f"{chr(65 + c)}{r + 1}", (x0 + 0.36 * cw, y0 + 0.3 * ch), 1.05 * k, ink, max(1, int(2 * k)))
    for c in range(COLS + 1):  # grid lines
        x = int(round(c * cw))
        cv2.line(img, (x, 0), (x, height), (20, 20, 20), max(1, int(2 * k)))
    for r in range(ROWS + 1):
        y = int(round(r * ch))
        cv2.line(img, (0, y), (width, y), (20, 20, 20), max(1, int(2 * k)))

    cx, cy = width // 2, height // 2
    for a, b in (((0, 0), (width, height)), ((width, 0), (0, height))):  # diagonals
        cv2.line(img, a, b, (255, 255, 255), max(1, int(3 * k)), cv2.LINE_AA)
    for p0, p1 in (((0, cy), (width, cy)), ((cx, 0), (cx, height))):  # crosshair
        cv2.line(img, p0, p1, (0, 0, 0), max(2, int(9 * k)))
        cv2.line(img, p0, p1, (255, 255, 255), max(1, int(4 * k)))
    for i, rad in enumerate((160, 128, 96, 64, 32)):  # bullseye
        cv2.circle(img, (cx, cy), int(rad * k), (255, 255, 255) if i % 2 == 0 else (0, 0, 0), -1, cv2.LINE_AA)
    cv2.circle(img, (cx, cy), int(160 * k), (0, 0, 0), max(1, int(3 * k)), cv2.LINE_AA)
    _text(img, "C", (cx, cy), 1.0 * k, (255, 0, 0), max(1, int(3 * k)))

    box = int(150 * k)  # corners
    for name, (x, y) in {"TL": (0, 0), "TR": (width - box, 0), "BL": (0, height - box), "BR": (width - box, height - box)}.items():
        cv2.rectangle(img, (x, y), (x + box, y + box), (255, 255, 255), -1)
        cv2.rectangle(img, (x, y), (x + box, y + box), (0, 0, 0), max(1, int(4 * k)))
        _text(img, name, (x + box / 2, y + box / 2), 2.0 * k, (0, 0, 0), max(1, int(4 * k)))
        bx = x + (int(12 * k) if x == 0 else box - int(12 * k))
        by = y + (int(12 * k) if y == 0 else box - int(12 * k))
        sx = 1 if x == 0 else -1
        sy = 1 if y == 0 else -1
        cv2.line(img, (bx, by), (bx + sx * int(70 * k), by), (220, 0, 0), max(1, int(8 * k)))
        cv2.line(img, (bx, by), (bx, by + sy * int(70 * k)), (220, 0, 0), max(1, int(8 * k)))

    s = 90 * k  # edge midpoints: arrows pointing out
    arrows = {"T": ((cx, 8 * k), (0, -1)), "B": ((cx, height - 8 * k), (0, 1)),
              "L": ((8 * k, cy), (-1, 0)), "R": ((width - 8 * k, cy), (1, 0))}
    for name, ((tx, ty), (dx, dy)) in arrows.items():
        px, py = -dy, dx
        tip = (tx, ty)
        b1 = (tx - dx * s + px * s * 0.6, ty - dy * s + py * s * 0.6)
        b2 = (tx - dx * s - px * s * 0.6, ty - dy * s - py * s * 0.6)
        pts = np.array([tip, b1, b2], np.int32)
        cv2.fillPoly(img, [pts], (255, 230, 0), cv2.LINE_AA)
        cv2.polylines(img, [pts], True, (0, 0, 0), max(1, int(3 * k)), cv2.LINE_AA)
        _text(img, name, (tx - dx * s * 0.62, ty - dy * s * 0.62), 1.3 * k, (0, 0, 0), max(1, int(3 * k)))
    return img


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("-o", "--out", default="testcard.png")
    ap.add_argument("--size", default="1920x1080")
    a = ap.parse_args()
    w, h = (int(x) for x in a.size.split("x"))
    cv2.imwrite(a.out, cv2.cvtColor(card(w, h), cv2.COLOR_RGB2BGR))
    print(f"wrote {a.out}")


if __name__ == "__main__":
    main()
