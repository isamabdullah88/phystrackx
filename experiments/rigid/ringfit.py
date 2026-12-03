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

The marked-size fit (ring_refine's `rim`, setting "ring_rim"): a small shiny ball's highlights are
stronger edges than its outline, so the ring above shrinks onto them (7.8 px found for a ball marked
at 12.5). This one keeps near the size marked, and uses the edges' direction too: a ball is darker
(or brighter) than what is around it all along its outline, and highlights are not. Edges count no
more than a few times the usual one (RIM_CAP), and fits that stand out from their neighbours' go.
Its shutter can be measured from the clip (`blur` shutter 0: measured_shutter).

No GUI here. Author: Isam Balghari
"""

from contextlib import closing

import cv2
import numpy as np

from core import threads

STRONG = 2.0      # Least strength (edge along the ring over the window's mean edge) to trust a fit
REACH = 0.5       # A fit may move the centre this many radii from the first guess
RIM_STRONG = 0.45   # The same for the marked-size fit, whose strength is 1 for a clean rim and about 0 for none
RIM_REACH = 0.8     # It may move further: it does not take to other edges so easily
RIM_CLEAR = 0.7     # A rim this strong is the ball's whatever its neighbours say
RIM_FAR = 1.4       # Where no rim is within RIM_REACH, one as clear as that is taken from this far
RIM_CAP = 2.0       # Edges over this many times the window's 75th percentile count as this many
RIM_SIZES = np.arange(0.85, 1.151, 0.05)   # The radii it tries, in marked radii
RIM_NEIGHBOURS = 4  # Fits on each side that a fit's shift is checked against
SHUTTER = 0.5       # The share of each frame the shutter is open, when it cannot be measured
_kernels: dict = {}


def blur_settings(values: dict) -> tuple[float, float] | None:
    """(shutter: the share of each frame it is open, 0 to measure it; the least smear to correct in px) when the
    settings ask for the motion blur correction ("blur_correction"), else None."""
    if not values.get("blur_correction"):
        return None
    return float(values.get("blur_shutter", SHUTTER)), float(values.get("blur_min_px", 2.0))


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

def _rim(r: float, dx: float, dy: float):
    """The edges (x and y gradients) of a bright disc of radius r smeared by (dx, dy); their strength
    sums to 1. To half a pixel of smear, as _smeared_ring."""
    if dx < 0 or (dx == 0 and dy < 0):
        dx, dy = -dx, -dy
    key = ("rim", round(r * 20), round(2 * dx), round(2 * dy))
    if key not in _kernels:
        dx, dy = key[2] / 2, key[3] / 2
        k = int(np.ceil(r + max(abs(dx), abs(dy)) / 2)) + 4
        yy, xx = np.mgrid[-k:k + 1, -k:k + 1].astype(np.float32)
        disc = np.clip(r + 0.5 - np.hypot(xx, yy), 0, 1).astype(np.float32)
        if dx or dy:
            disc = cv2.filter2D(disc, -1, smear_kernel(dx, dy), borderType=cv2.BORDER_CONSTANT)
        disc = cv2.GaussianBlur(disc, (0, 0), 0.8)
        gx, gy = cv2.Sobel(disc, cv2.CV_32F, 1, 0), cv2.Sobel(disc, cv2.CV_32F, 0, 1)
        total = float(cv2.magnitude(gx, gy).sum())
        _kernels[key] = gx / total, gy / total
    return _kernels[key]


def gradients(gray, p, half: int):
    """((x gradient, y gradient), window origin) in the window of `half` px around p, the strong ones
    cut to RIM_CAP and in units of it; None at the frame's border."""
    x0, y0 = int(round(p[0])) - half, int(round(p[1])) - half
    h, w = gray.shape[:2]
    if x0 < 0 or y0 < 0 or x0 + 2 * half + 1 > w or y0 + 2 * half + 1 > h:
        return None
    win = cv2.GaussianBlur(np.asarray(gray[y0:y0 + 2 * half + 1, x0:x0 + 2 * half + 1], np.float32), (0, 0), 0.8)
    gx, gy = cv2.Sobel(win, cv2.CV_32F, 1, 0), cv2.Sobel(win, cv2.CV_32F, 0, 1)
    size = cv2.magnitude(gx, gy)
    cap = RIM_CAP * max(float(np.percentile(size, 75)), 1e-3)
    share = 1 / np.maximum(size, cap)
    return (gx * share, gy * share), (x0, y0)


def _top(score, origin, p, reach):
    """(place, value) of the highest score within `reach` px of p, sub-pixel."""
    x0, y0 = origin
    yy, xx = np.mgrid[:score.shape[0], :score.shape[1]]
    score = np.where((xx + x0 - p[0]) ** 2 + (yy + y0 - p[1]) ** 2 > reach * reach, -9.0, score)
    y, x = np.unravel_index(int(np.argmax(score)), score.shape)
    best, at = float(score[y, x]), [float(x + x0), float(y + y0)]
    for i, (dy, dx) in enumerate(((0, 1), (1, 0))):
        if 0 < x < score.shape[1] - 1 and 0 < y < score.shape[0] - 1:
            a, c = score[y - dy, x - dx], score[y + dy, x + dx]
            if min(a, c) > -9 and a - 2 * best + c < 0:
                at[i] += 0.5 * (a - c) / (a - 2 * best + c)
    return np.array(at), best


def _rim_peak(grad, origin, p, r, reach, smear, sign):
    """(centre, strength) of the best rim of radius r within `reach` px of p. `sign`: 1 for a ball
    brighter than what is around it, -1 for a darker one."""
    tx, ty = _rim(r, float(smear[0]), float(smear[1]))
    score = sign * (cv2.filter2D(grad[0], -1, tx, borderType=cv2.BORDER_CONSTANT)
                    + cv2.filter2D(grad[1], -1, ty, borderType=cv2.BORDER_CONSTANT))
    return _top(score, origin, p, reach)


def fit_rim(windows, r0: float) -> tuple[float, int]:
    """(radius, sign) of the ball from (gradients, origin, p) of a few frames: the pair whose rim is
    strongest on them together, near the marked radius `r0`."""
    pairs = [(r0 * q, sign) for sign in (-1, 1) for q in RIM_SIZES]
    def strengths_of(window):
        return [_rim_peak(*window, r, RIM_REACH * r0, (0.0, 0.0), sign)[1] for r, sign in pairs]

    if not windows:
        return r0, -1
    return pairs[int(np.argmax(np.median(list(threads.each(strengths_of, windows)), axis=0)))]


def measured_shutter(looks, refs, r: float) -> float | None:
    """The share of each frame the shutter is open, measured from the clip: the ball's sharp picture
    (`refs`: (height, picture centred on the ball) of slow frames) smeared by that share of its move is
    what best matches the fast frames (`looks`: (height, picture around the ball, px moved per frame)),
    highlights and all. None with too few of either."""
    if len(looks) < 5 or len(refs) < 3:
        return None
    size = refs[0][1].shape[0] // 2
    yy, xx = np.mgrid[-size:size + 1, -size:size + 1]
    disc = np.clip(r - np.hypot(xx, yy), 0, 1).astype(np.float32)
    shares = np.arange(0, 1.01, 0.1)

    def matches(look):
        height, picture, move = look
        near = sorted(refs, key=lambda ref: abs(ref[0] - height))[:5]   # The light changes along the way
        out = []
        for share in shares:
            kernel = smear_kernel(*(share * move))
            cover = cv2.filter2D(disc, -1, kernel, borderType=cv2.BORDER_CONSTANT)
            inside = (cover > 0.8).astype(np.float32)   # Where it is the ball nearly all the time
            best = -1.0
            for _, ref in near:
                smeared = cv2.filter2D(ref * disc, -1, kernel, borderType=cv2.BORDER_CONSTANT)
                smeared = smeared / np.maximum(cover, 1e-3) * inside
                score = cv2.matchTemplate(picture, smeared, cv2.TM_CCOEFF_NORMED, mask=inside)
                best = max(best, float(np.nan_to_num(score, nan=-1.0, posinf=-1.0, neginf=-1.0).max()))
            out.append(best)
        return out

    return float(shares[int(np.argmax(np.mean(list(threads.each(matches, looks)), axis=0)))])


def _cut(picture, origin, p, half: int):
    """The square of `half` px around p (frame px) of a window of the frame, or None where it runs out."""
    x, y = float(p[0] - origin[0]), float(p[1] - origin[1])
    if min(x, y) < half or x > picture.shape[1] - 1 - half or y > picture.shape[0] - 1 - half:
        return None
    return cv2.getRectSubPix(picture, (2 * half + 1, 2 * half + 1), (x, y))


def _agreeing(times, shifts, limit: float) -> np.ndarray:
    """Which fits' shifts are within `limit` px of the median of their neighbours' (in time order)."""
    n, keep = len(times), np.ones(len(times), bool)
    for i in range(n):
        near = [j for j in range(max(0, i - RIM_NEIGHBOURS), min(n, i + RIM_NEIGHBOURS + 1)) if j != i]
        if len(near) >= 3:
            keep[i] = np.hypot(*(shifts[i] - np.median(shifts[near], axis=0))) <= limit
    return keep


def _moved(centre, shift) -> None:
    """Moves the track by the shifts (n, 2; NaN: not known, from those around it)."""
    known = np.nonzero(np.isfinite(shift[:, 0]))[0]
    if len(known):
        idx = np.arange(len(centre))
        for i in (0, 1):
            centre[:, i] += np.interp(idx, known, shift[known, i])


def _rim_refine(frames, centre, status, r0, times, report, blur, lost):
    """ring_refine by the marked-size fit."""
    pace = np.hypot(*_smears(centre, status, lost, (1.0, 0.0)).T)   # Px per frame
    half = int(np.ceil((RIM_SIZES[-1] + RIM_FAR) * r0)) + 5
    windows = {}   # Frame -> (gradients, window origin, its picture)

    def prepare(t, frame):
        gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY) if frame.ndim == 3 else frame
        for size in (half + int(np.ceil(min(pace[t], 4 * r0) / 2)) if blur else half,
                     int(np.ceil(1.15 * r0 + REACH * r0)) + 4):   # Less near the frame's border
            got = gradients(gray, centre[t], size)
            if got is not None:
                (x0, y0), side = got[1], 2 * size + 1
                return (*got, np.array(gray[y0:y0 + side, x0:x0 + side], np.float32))
        return None

    with closing(threads.ahead(frames, times, prepare)) as prepared:
        for i, (t, got) in enumerate(prepared):
            if report is not None:
                report(i, len(times))
            if got is not None:
                windows[t] = got
    slow = sorted(windows, key=lambda t: pace[t])[:max(15, len(windows) // 4)]
    r, sign = fit_rim([(*windows[t][:2], centre[t]) for t in sorted(slow)[::max(1, len(slow) // 25)]], r0)

    def fitted(smear):
        """(the track moved to the rims, the share of frames fitted, each frame's strength)."""
        def fit(t):
            near = _rim_peak(*windows[t][:2], centre[t], r, RIM_REACH * r, smear[t], sign)
            if near[1] >= RIM_STRONG:
                return near
            far = _rim_peak(*windows[t][:2], centre[t], r, RIM_FAR * r, smear[t], sign)
            return far if far[1] >= RIM_CLEAR else near

        fits = list(zip(windows, threads.each(fit, list(windows))))
        shift, strengths = np.full((len(centre), 2), np.nan), {t: strength for t, (_, strength) in fits}
        good = [(t, c - centre[t]) for t, (c, strength) in fits if strength >= RIM_STRONG]
        if good:
            at, moves = np.array([t for t, _ in good]), np.array([m for _, m in good])
            keep = _agreeing(at, moves, 0.35 * r) | np.array([strengths[t] >= RIM_CLEAR for t in at])
            shift[at[keep]] = moves[keep]
        out = centre.copy()
        _moved(out, shift)
        return out, float(np.isfinite(shift[:, 0]).sum()) / len(times), strengths

    still = np.zeros((len(centre), 2))
    out, share, strengths = fitted(still)
    if blur:
        shutter, least = blur
        speed = _smears(out, status, lost, (1.0, 0.0))   # Of the better track now
        if not shutter:
            moved, size = np.hypot(*speed.T), int(np.ceil(r)) + 2
            room = size + int(np.ceil(min(4 * r, moved.max()) / 2))   # A smeared ball fits in
            refs = [(out[t, 1], cut) for t in windows if moved[t] < 1.2 and strengths[t] >= RIM_CLEAR
                    and (cut := _cut(windows[t][2], windows[t][1], out[t], room)) is not None]
            fast = sorted((t for t in windows if 5 <= moved[t] < 4 * r and strengths[t] >= RIM_STRONG),
                          key=lambda t: -moved[t])[:120]
            looks = [(out[t, 1], cut, speed[t]) for t in fast
                     if (cut := _cut(windows[t][2], windows[t][1], out[t], room + 5)) is not None]
            shutter = measured_shutter(looks[::max(1, len(looks) // 40)], refs[::max(1, len(refs) // 60)], r)
            shutter = SHUTTER if shutter is None else shutter
        smear = shutter * speed
        size = np.hypot(*smear.T)
        smear[(size < least) | (size > 4 * r)] = 0.0
        out, share, _ = fitted(smear)
    return out, r, share


def ring_refine(frames, centre, status, r0: float, background=None, measured: int = 1, report=None,
                blur: tuple[float, float] | None = None, lost: int = 0,
                rim: bool = False):
    """Every frame whose status is `measured` moved to its ring centre where the ring is clear
    (STRONG) and within REACH radii; the others (and frames filled in between) move by the shift of
    the fits around them, so the track does not jump where a fit is missing. Reads those frames in
    order (`report(i, n)` as it goes). `blur` (blur_settings) corrects for motion blur (status `lost`
    frames give it no speed). `rim` takes the marked-size fit instead (see the top), which needs no
    background. Returns (centres, radius found, share of frames fitted)."""
    centre = np.array(centre, float)
    n = len(centre)
    times = np.nonzero(np.asarray(status) == measured)[0]
    if not len(times):
        return centre, r0, 0.0
    if rim:
        return _rim_refine(frames, centre, status, r0, times, report, blur, lost)
    blur = (blur[0] or SHUTTER, blur[1]) if blur else None   # Only the marked-size fit can measure the shutter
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
    _moved(centre, shift)
    return centre, r, fitted / len(times)
