"""Cumiana (IK1QFK) geophone multi-strip channel (image-only).

Source: ``http://www.vlf.it/cumiana/last-geophone-multistrip-slow.jpg``
-- an 812x611 JPEG from the same single-operator hobbyist station
as the VLF feed (HTTP only). Sixteen hourly strips, 0-6 Hz each,
newest hour on top; the header names the hour the top strip ends
(``[GEOPHONE/Hourly strips] 2026-11-14 03:00 UTC``). This is a
local-seismic view (ground motion at the station), independent of
the VLF spectrogram.

What the number means: each data pixel is mapped to its nearest
colour on the image's own header legend (labelled -100 dB on the
left, -50 dB on the right; the bar position is assumed linear in
dB), giving a dB value per pixel. Reported statistics are the mean
dB of the top (most recent) hourly strip, its 90th percentile, and
the fraction of its pixels above -70 dB. The dB values are
UNCALIBRATED proxies: the legend is the operator's display scale,
not a calibrated ground-velocity measurement, and white overlay
text/gridlines inside the strips read as maximum-scale pixels,
inflating the mean by a small constant. The white legend box that
sits on top of the newest strip is masked out of that strip's
statistics (its columns are recorded in the metrics). JPEG noise moves a pixel by
about one legend step (~0.8 dB).

Freshness: HTTP Last-Modified age, cutoff 120 min (hourly strips;
two missed updates). The top strip is found at runtime from the
black separator rows, so a small layout shift does not silently
misread a different hour.

Screening gate (relative, per image, not a tier rule): the top
strip's mean dB exceeds the 90th percentile of the sixteen strips'
means. A flag means "the most recent hour is louder than 90% of
the last sixteen hours at this station", nothing about causes.

Offline behaviour: falls back to a bundled real fetched image
(2026-11-14 03:00 UTC), labelled offline. A failed fetch, a changed
layout, or a stale image never fabricates ground-motion levels.
"""

from __future__ import annotations

import datetime
import os
from typing import Any

import numpy as np

from . import ChannelReading, utc_now_iso
from .image_common import (LayoutError, check_fresh, fetch_image,
                           legend_lut, load_rgb, parse_http_date,
                           scale_of, sha256_hex)

CHANNEL = "cumiana_geophone"
GEOPHONE_URL = ("http://www.vlf.it/cumiana/"
                "last-geophone-multistrip-slow.jpg")
TIMEOUT_S = 15.0
# Hourly strips. 120 min = two missed updates.
STALE_CUTOFF_MIN = 120.0

# Geometry, measured from the real image (see follow-up notes).
IMG_W, IMG_H = 812, 611
LEGEND_X0, LEGEND_X1 = 548, 608   # -100 dB -> -50 dB header bar
LEGEND_Y0, LEGEND_Y1 = 8, 16
# White legend box around the bar, measured from the real image.
# It overlaps the TOP strip only (rows 4..33) in columns 528..642,
# plus the first row of the second strip: those pixels are legend
# furniture, not ground motion, so they are masked out of the strip
# statistics (see analyze()).
LEGEND_BOX = (528, 5, 642, 43)    # (x0, y0, x1, y1) inclusive
HEADER_ROWS = 4                   # white header strip at the top
DARK_ROW_MAX = 45.0               # separator rows are near-black
MIN_STRIPS = 12
MAX_STRIPS = 20

_FIXTURE = os.path.join(os.path.dirname(__file__), "fixtures",
                        "cumiana_geophone_fixture.jpg")
# Fixture Last-Modified, recorded at fetch time (2026-11-14 03:32 UTC).
FIXTURE_LAST_MODIFIED = "Sat, 14 Nov 2026 03:00:00 GMT"


def _find_strips(img: np.ndarray) -> list[tuple[int, int]]:
    """Hourly strips from the black separator rows.

    Returns [(y0, y1), ...] top to bottom, excluding the header.
    Separators are runs of rows whose mean luminance is under
    DARK_ROW_MAX; they repeat on a ~36 px pitch. The separator
    between the top strip and the second one is faint (bright signal
    bleeds into it), so the pitch is measured from the clear
    separators and extrapolated one step up to recover it -- the
    strip labels confirm the top strip is a single hour.
    """
    rowmean = img.mean(axis=2).mean(axis=1)
    dark = rowmean < DARK_ROW_MAX
    runs: list[tuple[int, int]] = []
    start: int | None = None
    for y, is_dark in enumerate(dark):
        if is_dark and start is None:
            start = y
        elif not is_dark and start is not None:
            runs.append((start, y - 1))
            start = None
    if start is not None:
        runs.append((start, len(dark) - 1))
    # Merge runs split by a single brighter row (a time label crossing
    # the separator): runs less than 4 rows apart are one separator.
    merged: list[tuple[int, int]] = []
    for (s, e) in runs:
        if merged and s - merged[-1][1] <= 4:
            merged[-1] = (merged[-1][0], e)
        else:
            merged.append((s, e))
    runs = merged
    # Separator runs after the header (the header separator is at
    # rows 1-3 and is not a strip boundary).
    runs = [(s, e) for (s, e) in runs if s > HEADER_ROWS]
    if len(runs) < 3:
        raise LayoutError(
            f"cumiana_geophone: only {len(runs)} separator runs found")
    centers = np.array([(s + e) / 2.0 for (s, e) in runs])
    diffs = np.diff(centers)
    pitch = float(np.median(diffs))
    if not (30.0 <= pitch <= 42.0):
        raise LayoutError(
            f"cumiana_geophone: separator pitch {pitch:.1f} px, "
            f"expected 30-42")
    if np.any(np.abs(diffs - pitch) > 3.0):
        raise LayoutError(
            "cumiana_geophone: irregular separator spacing "
            f"{np.round(diffs, 1).tolist()}")
    # Extrapolate separator centres to the header and the bottom.
    all_centers = list(centers)
    while all_centers[0] - pitch > HEADER_ROWS + 10:
        all_centers.insert(0, all_centers[0] - pitch)
    while all_centers[-1] + pitch < IMG_H - 10:
        all_centers.append(all_centers[-1] + pitch)
    half = 4  # separator half-width in rows
    strips: list[tuple[int, int]] = []
    prev_end = HEADER_ROWS - 1
    for c in all_centers:
        s0, s1 = int(round(c)) - half, int(round(c)) + half
        strips.append((prev_end + 1, s0 - 1))
        prev_end = s1
    strips.append((prev_end + 1, IMG_H - 1))
    return [(y0, y1) for (y0, y1) in strips if y1 - y0 >= 20]


def _validate_layout(img: np.ndarray, strips: list[tuple[int, int]]) -> None:
    if img.shape != (IMG_H, IMG_W, 3):
        raise LayoutError(
            f"cumiana_geophone image shape {img.shape} != "
            f"{(IMG_H, IMG_W, 3)}")
    if not (MIN_STRIPS <= len(strips) <= MAX_STRIPS):
        raise LayoutError(
            f"cumiana_geophone: found {len(strips)} strips, "
            f"expected {MIN_STRIPS}-{MAX_STRIPS}")
    y0, y1 = strips[0]
    if not (25 <= y1 - y0 <= 50):
        raise LayoutError(
            f"cumiana_geophone: top strip height {y1 - y0} px, "
            f"expected 25-50")


def _legend(img: np.ndarray) -> np.ndarray:
    lut = legend_lut(img, LEGEND_X0, (LEGEND_Y0 + LEGEND_Y1) / 2,
                     LEGEND_X1, (LEGEND_Y0 + LEGEND_Y1) / 2,
                     n=64, thickness=LEGEND_Y1 - LEGEND_Y0 + 1)
    if lut[0].sum() > 150:
        raise LayoutError("cumiana_geophone legend low end is not dark")
    if not (lut[32][0] > 120 and lut[32][0] > lut[32][2] + 40):
        raise LayoutError("cumiana_geophone legend has no warm step")
    if lut[63].sum() < 600:
        raise LayoutError("cumiana_geophone legend high end is not bright")
    # The white legend box must still sit where measured; if the
    # operator moved it, the strip mask below would be wrong.
    # Inside the box the mean luminance is high (white background
    # around the bar); the row just below it is dark (box border).
    bx0, by0, bx1, by1 = LEGEND_BOX
    if img[by0:by1 + 1, bx0:bx1 + 1].mean() < 120:
        raise LayoutError("cumiana_geophone legend box moved")
    if img[by1 + 1, bx0:bx1 + 1].mean() > 60:
        raise LayoutError("cumiana_geophone legend box bottom moved")
    return lut


def _db(pixels: np.ndarray, lut: np.ndarray) -> np.ndarray:
    return -100.0 + 50.0 * scale_of(pixels, lut)


def _strip_db(img: np.ndarray, lut: np.ndarray, y0: int, y1: int) -> np.ndarray:
    """dB values for one strip, with the legend box masked to NaN."""
    arr = _db(img[y0:y1 + 1, :], lut)
    bx0, by0, bx1, by1 = LEGEND_BOX
    r0, r1 = max(by0, y0), min(by1, y1)
    if r1 >= r0:
        arr[r0 - y0:r1 - y0 + 1, bx0:bx1 + 1] = np.nan
    return arr


def analyze(img: np.ndarray, image_sha256: str,
            last_modified: datetime.datetime) -> dict[str, Any]:
    """Pixel analysis of one Cumiana geophone multi-strip image."""
    strips = _find_strips(img)
    _validate_layout(img, strips)
    lut = _legend(img)
    means = np.array([np.nanmean(_strip_db(img, lut, y0, y1))
                      for (y0, y1) in strips])
    y0, y1 = strips[0]
    top = _strip_db(img, lut, y0, y1)
    return {
        "image_sha256": image_sha256[:16],
        "last_modified_utc": last_modified.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "n_strips": len(strips),
        "top_strip_rows": [y0, y1],
        "legend_box_excluded": list(LEGEND_BOX),
        "top_strip_mean_db": round(float(np.nanmean(top)), 1),
        "top_strip_p90_db": round(float(np.nanpercentile(top, 90)), 1),
        "top_strip_frac_above_minus70_db": round(
            float(np.nanmean(top > -70)), 3),
        "strips_median_db": round(float(np.median(means)), 1),
        "strips_p90_db": round(float(np.percentile(means, 90)), 1),
    }


def summarize(metrics: dict[str, Any]) -> tuple[dict[str, Any], bool]:
    """Relative gate: top strip mean vs the p90 of all strips' means."""
    flag = (metrics["top_strip_mean_db"] > metrics["strips_p90_db"])
    return metrics, bool(flag)


def _load_fixture() -> tuple[np.ndarray, str, datetime.datetime]:
    with open(_FIXTURE, "rb") as fh:
        data = fh.read()
    lm = parse_http_date(FIXTURE_LAST_MODIFIED)
    assert lm is not None
    return load_rgb(data), sha256_hex(data), lm


def collect(geophone_url: str = GEOPHONE_URL) -> ChannelReading:
    """Collect the latest Cumiana geophone strips as numbers."""
    offline = False
    note = ""
    try:
        data, headers = fetch_image(geophone_url)
        last_modified = parse_http_date(headers.get("last-modified"))
        check_fresh(last_modified,
                    datetime.datetime.now(datetime.timezone.utc),
                    STALE_CUTOFF_MIN, "cumiana_geophone")
        assert last_modified is not None
        img = load_rgb(data)
        metrics = analyze(img, sha256_hex(data), last_modified)
        metrics, flag = summarize(metrics)
    except Exception as exc:  # noqa: BLE001 - fixture fallback below
        img, sha, lm = _load_fixture()
        metrics = analyze(img, sha, lm)
        metrics, flag = summarize(metrics)
        offline = True
        note = f"offline fixture used ({type(exc).__name__}: {exc})"
    if flag:
        note = (note + " " if note else "") + (
            f"top strip {metrics['top_strip_mean_db']} dB > "
            f"strips p90 {metrics['strips_p90_db']} dB")
    return ChannelReading(
        timestamp_utc=utc_now_iso(),
        channel=CHANNEL,
        metrics=metrics,
        anomaly_flag=flag,
        notes=note or "quiet",
        offline=offline,
    )
