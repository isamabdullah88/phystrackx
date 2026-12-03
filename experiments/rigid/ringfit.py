"""
ringfit.py

The ball's geometric centre from its round outline: a ring of the ball's radius is laid where the
picture's edges are strongest. A blob centre (blobtracker.py) is the middle of what stands out,
and a shiny ball's highlights pull it toward them, more so when motion blur smears them; the
outline is round whatever is inside it, and blur spreads it evenly both ways, so its centre stays
put.

With the clip's still background (background.py), the edges are those of what differs from it, so
a tube wall or a ruler line that runs along the ball's edge does not pull the ring onto itself.

- fit_radius: the ball's radius, from a few frames (a hand-drawn selection is rarely tight).
- ring_centre: the centre on one frame, near a first guess.
- ring_refine: every measured frame of a track moved to its ring centre (tracks from cliptrack).

Motion blur (ring_refine's `blur`): while the shutter is open a fast ball moves, so its picture is a
disc smeared along its path and its outline is no ring. Where the track's speed says the smear is
long enough to matter, the outline of a disc smeared by that much is laid instead; its middle is
where the ball was halfway through the exposure, on every frame.

No GUI here. Author: Isam Balghari
"""

from contextlib import closing

import cv2
import numpy as np

from core import threads

STRONG = 2.0      # Least strength (edge along the ring over the window's mean edge) to trust a fit
REACH = 0.5       # A fit may move the centre this many radii from the first guess
_kernels: dict = {}


def blur_settings(values: dict) -> tuple[float, float] | None:
    """(shutter: the share of each frame it is open, the least smear to correct in px) when the
    settings ask for the motion blur correction ("blur_correction"), else None."""
    if not values.get("blur_correction"):
        return None
    return float(values.get("blur_shutter", 0.5)), float(values.get("blur_min_px", 2.0))


def smear_kernel(dx: float, dy: float) -> np.ndarray:
    """The blur of a move of (dx, dy) px at a steady speed, as a convolution kernel (sum 1)."""
    k = int(np.ceil(max(abs(dx), abs(dy)) / 2)) + 1
    kernel = np.zeros((2 * k + 1, 2 * k + 1), np.float32)
    for u in np.linspace(-0.5, 0.5, 4 * k + 5):
        x, y = k + u * dx, k + u * dy
        x0, y0 = int(np.floor(x)), int(np.floor(y))
        fx, fy = x - x0, y - y0
        for j, i, weight in ((y0, x0, (1 - fx) * (1 - fy)), (y0, x0 + 1, fx * (1 - fy)),
                             (y0 + 1, x0, (1 - fx) * fy), (y0 + 1, x0 + 1, fx * fy)):
            if weight > 0:
                kernel[j, i] += weight
    return kernel / kernel.sum()


def _smeared_ring(r: float, dx: float, dy: float) -> np.ndarray:
    """The outline (edge strength, as `edges` finds it) of a disc of radius r smeared by (dx, dy),
    summing to 1. To half a pixel of smear, so that a track's frames share them."""
    if dx < 0 or (dx == 0 and dy < 0):   # There and back smear alike
        dx, dy = -dx, -dy
    key = (round(r * 20), round(2 * dx), round(2 * dy))
    if key not in _kernels:
        dx, dy = key[1] / 2, key[2] / 2
        k = int(np.ceil(r + max(abs(dx), abs(dy)) / 2)) + 4
        yy, xx = np.mgrid[-k:k + 1, -k:k + 1].astype(np.float32)
        disc = np.clip(r + 0.5 - np.hypot(xx, yy), 0, 1).astype(np.float32)
        disc = cv2.filter2D(disc, -1, smear_kernel(dx, dy), borderType=cv2.BORDER_CONSTANT)
        disc = cv2.GaussianBlur(disc, (0, 0), 0.8)
        edge = cv2.magnitude(cv2.Sobel(disc, cv2.CV_32F, 1, 0), cv2.Sobel(disc, cv2.CV_32F, 0, 1))
        _kernels[key] = edge / edge.sum()
    return _kernels[key]


def _smears(centre, status, lost: int, blur) -> np.ndarray:
    """(n, 2): how far the ball moved while the shutter was open on each frame, from the track's speed
    there; zero where that is less than the least smear to correct, or not known."""
    n = len(centre)
    smear = np.zeros((n, 2))
    if blur is None or n < 2:
        return smear
    shutter, least = blur
    seen = np.asarray(status) != lost
    for t in range(n):
        a, b = max(0, t - 1), min(n - 1, t + 1)
        a, b = a if seen[a] else t, b if seen[b] else t
        if seen[t] and b > a:
            smear[t] = shutter * (centre[b] - centre[a]) / (b - a)
    smear[np.hypot(*smear.T) < least] = 0.0
    return smear


def _ring(r: float, width: float = 0.7) -> np.ndarray:
    """A ring of radius r (a Gaussian profile `width` px across), summing to 1."""
    key = round(r * 20)
    if key not in _kernels:
        k = int(np.ceil(r + 3 * width))
        yy, xx = np.mgrid[-k:k + 1, -k:k + 1].astype(np.float32)
        ring = np.exp(-((np.hypot(xx, yy) - r) ** 2) / (2 * width * width)).astype(np.float32)
        _kernels[key] = ring / ring.sum()
    return _kernels[key]


def edges(gray, background, p, half: int, scale: float = 1.0):
    """Edge strength (gradient magnitude) in the window of `half` px around p of the grey frame,
    or of its difference from the background (`scale`: the frame's brightness over the
    background's). Returns (edges, window origin) or None at the frame's border."""
    x0, y0 = int(round(p[0])) - half, int(round(p[1])) - half
    h, w = gray.shape[:2]
    if x0 < 0 or y0 < 0 or x0 + 2 * half + 1 > w or y0 + 2 * half + 1 > h:
        return None
    win = np.asarray(gray[y0:y0 + 2 * half + 1, x0:x0 + 2 * half + 1], np.float32)
    if background is not None:
        win = np.abs(win - background[y0:y0 + 2 * half + 1, x0:x0 + 2 * half + 1] * scale)
    win = cv2.GaussianBlur(win, (0, 0), 0.8)
    return cv2.magnitude(cv2.Sobel(win, cv2.CV_32F, 1, 0), cv2.Sobel(win, cv2.CV_32F, 0, 1)), (x0, y0)


def _peak(edge, origin, p, r, reach, smear=(0.0, 0.0)):
    """(centre, strength) of the best ring of radius r within `reach` px of p, sub-pixel; of the
    outline of a disc smeared by `smear`, when that is not zero."""
    ring = _ring(r)
    share = 1.0    # A longer outline is thinner spread: its strength is put on the ring's scale
    if smear[0] or smear[1]:
        smeared = _smeared_ring(r, float(smear[0]), float(smear[1]))
        share = float((smeared ** 2).sum() / (ring ** 2).sum())
        ring = smeared
    score = cv2.filter2D(edge, -1, ring, borderType=cv2.BORDER_CONSTANT)
    x0, y0 = origin
    yy, xx = np.mgrid[:score.shape[0], :score.shape[1]]
    far = (xx + x0 - p[0]) ** 2 + (yy + y0 - p[1]) ** 2 > reach * reach
    score[far] = -1
    y, x = np.unravel_index(int(np.argmax(score)), score.shape)
    best = float(score[y, x])
    dx = dy = 0.0
    if 0 < x < score.shape[1] - 1 and min(score[y, x - 1], score[y, x + 1]) >= 0:
        a, b, c = score[y, x - 1], best, score[y, x + 1]
        dx = 0.5 * (a - c) / (a - 2 * b + c) if a - 2 * b + c < 0 else 0.0
    if 0 < y < score.shape[0] - 1 and min(score[y - 1, x], score[y + 1, x]) >= 0:
        a, b, c = score[y - 1, x], best, score[y + 1, x]
        dy = 0.5 * (a - c) / (a - 2 * b + c) if a - 2 * b + c < 0 else 0.0
    return np.array([x + x0 + dx, y + y0 + dy]), best / max(float(edge.mean()), 1e-6) / share


def ring_centre(gray, background, p, r: float, reach: float | None = None, scale: float = 1.0):
    """(centre, strength) of the ball of radius r near p; strength about 1 means no ring there,
    STRONG or more a clear one. (p, 0) at the frame's border."""
    reach = REACH * r if reach is None else reach
    got = edges(gray, background, p, int(np.ceil(r + reach)) + 4, scale)
    if got is None:
        return np.asarray(p, float), 0.0
    return _peak(*got, p, r, reach)


def fit_radius(windows, r0: float) -> float:
    """The ball's radius from (edges, origin, p) of a few frames: the radius from 0.6 to 1.15 of
    the selection's `r0` whose ring is strongest on most of them (the median of each one's best)."""
    radii = r0 * np.arange(0.6, 1.151, 0.025)
    def strengths_of(window):
        return [_peak(*window, r, REACH * r0)[1] for r in radii]

    best = [radii[int(np.argmax(strengths))] for strengths in threads.each(strengths_of, windows)
            if max(strengths) >= STRONG]
    return float(np.median(best)) if best else r0


def ring_refine(frames, centre, status, r0: float, background=None, measured: int = 1, report=None,
                blur: tuple[float, float] | None = None, lost: int = 0):
    """Every frame whose status is `measured` moved to its ring centre where the ring is clear
    (STRONG) and within REACH radii; the others (and frames filled in between) move by the shift of
    the fits around them, so the track does not jump where a fit is missing. Reads those frames in
    order (`report(i, n)` as it goes). `blur` (blur_settings) corrects for motion blur (status `lost`
    frames give it no speed). Returns (centres, radius found, share of frames fitted)."""
    centre = np.array(centre, float)
    n = len(centre)
    times = np.nonzero(np.asarray(status) == measured)[0]
    if not len(times):
        return centre, r0, 0.0
    half = int(np.ceil(1.15 * r0 + REACH * r0)) + 4
    bg_mean = float(background.mean()) if background is not None else 1.0
    windows = {}
    smear = _smears(centre, status, lost, blur)
    lengths = np.hypot(*smear.T)

    def prepare(t, frame):
        gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY) if frame.ndim == 3 else frame
        scale = float(gray.mean()) / max(bg_mean, 1e-3) if background is not None else 1.0
        return edges(gray, background, centre[t], half + int(np.ceil(lengths[t] / 2)), scale)

    with closing(threads.ahead(frames, times, prepare)) as prepared:
        for i, (t, got) in enumerate(prepared):
            if report is not None:
                report(i, len(times))
            if got is not None:
                windows[t] = got
    sharp = [t for t in windows if lengths[t] == 0] or list(windows)   # The radius is read off sharp frames
    picks = sharp[:: max(1, len(sharp) // 15)]
    r = fit_radius([(*windows[t], centre[t]) for t in picks], r0)
    shift, fitted = np.full((n, 2), np.nan), 0
    fits = threads.each(lambda item: _peak(*item[1], centre[item[0]], r, REACH * r, smear[item[0]]),
                        list(windows.items()))
    for t, (c, strength) in zip(windows, fits):
        if strength >= STRONG and np.hypot(*(c - centre[t])) <= REACH * r:
            shift[t], fitted = c - centre[t], fitted + 1
    known = np.nonzero(np.isfinite(shift[:, 0]))[0]
    if len(known):
        idx = np.arange(n)
        centre[:, 0] += np.interp(idx, known, shift[known, 0])
        centre[:, 1] += np.interp(idx, known, shift[known, 1])
    return centre, r, fitted / len(times)
