"""Cumiana (IK1QFK) E-VLF spectrogram channel (image-only).

Source: ``http://www.vlf.it/cumiana/last_E-VLF.jpg`` -- an 842x573
JPEG from a single-operator hobbyist station (HTTP only; HTTPS to
vlf.it fails). The operator's own page states the picture updates
every 30 minutes and shows the last 8 hours, all times UTC; the
image itself carries an embedded ``Date=... Time=...`` stamp that
agrees with the HTTP Last-Modified header. Two panels: 1-15000 Hz
on top, a 200-1400 Hz zoom below. The 7.83 Hz Schumann line is NOT
resolvable here (it sits in the bottom pixel row of the top panel),
so this channel measures VLF background, not Schumann power.

What the number means: each data pixel is mapped to its nearest
colour on the image's own header legend (labelled -100 dB on the
left, -50 dB on the right; the bar position is assumed linear in
dB), giving a dB value per pixel. Reported statistics are means
over the most recent ~30 min of columns (45 px at 90 px/h). The dB
values are UNCALIBRATED proxies: the legend is the operator's
display scale, not a calibrated field-strength measurement, and
JPEG noise moves a pixel by about one legend step (~0.8 dB).

Freshness: HTTP Last-Modified age, cutoff 60 min (two missed
30-min updates; the operator's stated 30-min cadence was observed
at 15 min on 2026-11-14). The data right edge is detected from the
image itself, not from Last-Modified: the generator lays the 8 h
window out with "now" at a fixed panel position (x~698) and a
~28-min future margin, while the dashed 2 h gridlines scroll left
at 90 px/h underneath (03:30 UTC: lines at 23/203/383/563;
03:45 UTC: 180/360/540). A layout change is refused, never
papered over: the edge must be a sharp step-down inside
x 670-720 and at least three gridlines must be found 170-190 px
apart.

Screening gate (relative, per image, not a tier rule): the recent
30-min mean dB in the 200-1400 Hz panel exceeds the 90th percentile
of that panel's per-column means over the 8 h window. A flag means
"the low VLF band is louder right now than in 90% of the last
eight hours", nothing about causes.

Offline behaviour: falls back to a bundled real fetched image
(2026-11-14 03:30 UTC), labelled offline. A failed fetch, a changed
layout, or a stale image never fabricates VLF levels.
"""

from __future__ import annotations

import datetime
import os
from typing import Any

import numpy as np

from . import ChannelReading, utc_now_iso
from .image_common import (LayoutError, StaleFeedError, check_fresh,
                           fetch_image, legend_lut, load_rgb,
                           parse_http_date, scale_of, sha256_hex)

CHANNEL = "cumiana_vlf"
CUMIANA_URL = "http://www.vlf.it/cumiana/last_E-VLF.jpg"
TIMEOUT_S = 15.0
# Operator page: picture updates every 30 min. 60 min = two missed
# updates.
STALE_CUTOFF_MIN = 60.0

# Geometry, measured from the real image (see follow-up notes).
IMG_W, IMG_H = 842, 573
TOP_Y0, TOP_Y1 = 80, 412       # 14000 Hz -> 0 Hz
BOT_Y0, BOT_Y1 = 414, 571       # 1400 Hz -> 200 Hz
PANEL_X1 = 740                 # spectrogram right edge (trace plot after)
PX_PER_HOUR = 90.0
EDGE_X_LO, EDGE_X_HI = 670, 720  # data edge lives near x~698 (fixed "now")
GRID_SPACING_MIN, GRID_SPACING_MAX = 170, 190  # 2 h at 90 px/h
GRID_MIN_LINES = 3             # a 2 h line can scroll off the left edge
LEGEND_X0, LEGEND_X1 = 348, 422   # -100 dB -> -50 dB header bar
LEGEND_Y0, LEGEND_Y1 = 10, 18
RECENT_COLS = 45               # ~30 min at 90 px/h

_FIXTURE = os.path.join(os.path.dirname(__file__), "fixtures",
                        "cumiana_vlf_fixture.jpg")
# Fixture Last-Modified, recorded at fetch time (2026-11-14 03:32 UTC).
FIXTURE_LAST_MODIFIED = "Sat, 14 Nov 2026 03:30:00 GMT"


def _validate_layout(img: np.ndarray) -> None:
    if img.shape != (IMG_H, IMG_W, 3):
        raise LayoutError(
            f"cumiana_vlf image shape {img.shape} != {(IMG_H, IMG_W, 3)}")
    white = (img[:, :, 0] > 200) & (img[:, :, 1] > 200) & (img[:, :, 2] > 200)
    for y in (77, 78, 413):
        if white[y, 0:PANEL_X1].mean() < 0.8:
            raise LayoutError(f"cumiana_vlf separator row {y} missing")


def _detect_gridlines(img: np.ndarray) -> list[int]:
    """Dashed 2 h gridlines: columns ~50% white in the top panel.

    Their absolute positions scroll left at 90 px/h as the window
    follows "now", so they are detected, not hardcoded (03:30 UTC:
    23/203/383/563; 03:45 UTC: 180/360/540). Returns the line
    columns, left to right.
    """
    white = (img[:, :, 0] > 200) & (img[:, :, 1] > 200) & (img[:, :, 2] > 200)
    colfrac = white[TOP_Y0:TOP_Y1, 0:PANEL_X1].mean(axis=0)
    lines = [x for x in range(1, PANEL_X1 - 1)
             if colfrac[x] > 0.3
             and colfrac[x] >= colfrac[x - 1]
             and colfrac[x] >= colfrac[x + 1]]
    if len(lines) < GRID_MIN_LINES:
        raise LayoutError(
            f"cumiana_vlf: only {len(lines)} gridlines found, "
            f"need >= {GRID_MIN_LINES}")
    for a, b in zip(lines, lines[1:]):
        if not (GRID_SPACING_MIN <= b - a <= GRID_SPACING_MAX):
            raise LayoutError(
                f"cumiana_vlf: gridline spacing {b - a} px out of range")
    return lines


def _detect_edge_x(img: np.ndarray) -> int:
    """Data right edge: the sharp step-down in bottom-panel brightness.

    The generator keeps "now" at a fixed panel position (x~698)
    with a static future margin after it, so the edge is the
    strongest 10-column step-down inside x 670-720. The future
    region's brightest 10-column mean is ~50; inside the data it
    is >= 82, so the step is unambiguous.
    """
    lum = img[BOT_Y0:BOT_Y1, :].mean(axis=2).mean(axis=0)
    trail = np.array([lum[max(0, x - 9):x + 1].mean()
                      for x in range(PANEL_X1)])
    lead = np.array([lum[x + 1:x + 11].mean() for x in range(PANEL_X1)])
    step = trail - lead
    window = step[EDGE_X_LO:EDGE_X_HI + 1]
    edge_x = int(window.argmax()) + EDGE_X_LO
    if step[edge_x] < 30:
        raise LayoutError(
            f"cumiana_vlf: no sharp data edge in x {EDGE_X_LO}-{EDGE_X_HI} "
            f"(best step {step[edge_x]:.1f})")
    return edge_x


def _legend(img: np.ndarray) -> np.ndarray:
    lut = legend_lut(img, LEGEND_X0, (LEGEND_Y0 + LEGEND_Y1) / 2,
                     LEGEND_X1, (LEGEND_Y0 + LEGEND_Y1) / 2,
                     n=64, thickness=LEGEND_Y1 - LEGEND_Y0 + 1)
    if lut[0].sum() > 120:
        raise LayoutError("cumiana_vlf legend low end is not dark")
    if not (lut[30][0] > 200 and lut[30][1] > 200):
        raise LayoutError("cumiana_vlf legend has no yellow-white step")
    if not (lut[63][0] > 200 and lut[63][1] < 80 and lut[63][2] < 80):
        raise LayoutError("cumiana_vlf legend high end is not red")
    return lut


def _db(pixels: np.ndarray, lut: np.ndarray) -> np.ndarray:
    return -100.0 + 50.0 * scale_of(pixels, lut)


def analyze(img: np.ndarray, image_sha256: str,
            last_modified: datetime.datetime) -> dict[str, Any]:
    """Pixel analysis of one Cumiana VLF spectrogram."""
    _validate_layout(img)
    _detect_gridlines(img)
    lut = _legend(img)
    edge_x = _detect_edge_x(img)
    recent_x0 = max(edge_x - RECENT_COLS + 1, 0)
    bot = _db(img[BOT_Y0:BOT_Y1, 0:edge_x + 1], lut)
    bot_colmeans = bot.mean(axis=0)
    bot_recent = bot[:, recent_x0:]
    # Top panel 3-10 kHz: y = TOP_Y1 - f/14000 * (TOP_Y1 - TOP_Y0).
    y_10k = TOP_Y1 - int(10000 / 14000 * (TOP_Y1 - TOP_Y0))
    y_3k = TOP_Y1 - int(3000 / 14000 * (TOP_Y1 - TOP_Y0))
    top_recent = _db(img[y_10k:y_3k + 1, recent_x0:edge_x + 1], lut)
    top_all = _db(img[y_10k:y_3k + 1, 0:edge_x + 1], lut)
    return {
        "image_sha256": image_sha256[:16],
        "last_modified_utc": last_modified.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "data_edge_x": edge_x,
        "vlf_low_band_recent_db": round(float(bot_recent.mean()), 1),
        "vlf_low_band_p90_db": round(
            float(np.percentile(bot_colmeans, 90)), 1),
        "vlf_low_band_median_db": round(float(np.median(bot_colmeans)), 1),
        "vlf_3_10khz_recent_db": round(float(top_recent.mean()), 1),
        "vlf_3_10khz_mean_db": round(float(top_all.mean()), 1),
    }


def summarize(metrics: dict[str, Any]) -> tuple[dict[str, Any], bool]:
    """Relative gate: recent low-band mean vs its own 8 h p90."""
    flag = (metrics["vlf_low_band_recent_db"]
            > metrics["vlf_low_band_p90_db"])
    return metrics, bool(flag)


def _load_fixture() -> tuple[np.ndarray, str, datetime.datetime]:
    with open(_FIXTURE, "rb") as fh:
        data = fh.read()
    lm = parse_http_date(FIXTURE_LAST_MODIFIED)
    assert lm is not None
    return load_rgb(data), sha256_hex(data), lm


def collect(cumiana_url: str = CUMIANA_URL) -> ChannelReading:
    """Collect the latest Cumiana VLF spectrogram as numbers."""
    offline = False
    note = ""
    try:
        data, headers = fetch_image(cumiana_url)
        last_modified = parse_http_date(headers.get("last-modified"))
        check_fresh(last_modified,
                    datetime.datetime.now(datetime.timezone.utc),
                    STALE_CUTOFF_MIN, "cumiana_vlf")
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
            f"low band {metrics['vlf_low_band_recent_db']} dB > "
            f"8h p90 {metrics['vlf_low_band_p90_db']} dB")
    return ChannelReading(
        timestamp_utc=utc_now_iso(),
        channel=CHANNEL,
        metrics=metrics,
        anomaly_flag=flag,
        notes=note or "quiet",
        offline=offline,
    )
