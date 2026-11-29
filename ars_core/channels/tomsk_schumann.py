"""Tomsk Schumann-resonance spectrogram channel (image-only).

Source: Space Observing System, Tomsk State University --
``https://sos70.ru/provider.php?file=shm.jpg`` -- a 1540x460 JPEG
spectrogram, 0-40 Hz vertical, 72 h horizontal (three day blocks),
refreshed by the operator on an unconfirmed cadence (third-party
dashboards report ~4 min; our own five fetches 03:32-03:40 UTC on
2026-11-14 were byte-identical, so the true cadence is longer than
4 min or phase-aligned -- see the follow-up notes). The server sends
no Last-Modified header, so freshness is proven from inside the
image: the data's right edge is the newest sample, and its position
maps to a Tomsk-local time (UTC+7). The channel refuses the image
when that edge is older than the cutoff.

What the number means: for each Schumann band (7.83, 14.1, 20.3,
26.4 Hz, +-0.8 Hz) the mean position along the image's own colour
legend over the most recent ~30 min of columns (0 = legend low end,
black; 1 = legend high end, white). It is an UNCALIBRATED proxy for
band power: the legend carries no dB labels, the mapping from legend
position to physical power is unknown, and JPEG noise moves a pixel
by about one legend step. The number is comparable within one image
and across images only as a relative level, never as an absolute
measurement.

Screening gate (relative, per image, not a tier rule): the recent
30-min mean legend position in the 7.83 Hz band exceeds the 90th
percentile of that same band's per-column means over the 72 h in the
image. A flag means "the first Schumann band is brighter right now
than in 90% of the last three days", nothing about causes.

Offline behaviour: falls back to a bundled real fetched image
(2026-11-14 03:32 UTC), labelled offline. A failed fetch, a changed
layout, or a stale data edge never fabricates band power.
"""

from __future__ import annotations

import datetime
import os
from typing import Any

import numpy as np

from . import ChannelReading, utc_now_iso
from .image_common import (LayoutError, StaleFeedError, fetch_image,
                           legend_lut, load_rgb, scale_of, sha256_hex)

CHANNEL = "tomsk_schumann"
TOMSK_URL = "https://sos70.ru/provider.php?file=shm.jpg"
TIMEOUT_S = 15.0
# Freshness: the operator's cadence is unconfirmed (see module docstring);
# 30 min is two missed cycles even on a 15-min cadence, and the 72 h
# window makes a 30-min-old edge useless as "recent" anyway.
STALE_CUTOFF_MIN = 30.0
TOMSK_UTC_OFFSET_H = 7

# Geometry, measured from the real image (see follow-up notes).
IMG_W, IMG_H = 1540, 460
PLOT_X0, PLOT_X1 = 59, 1501       # white axis border columns
PLOT_Y0, PLOT_Y1 = 29, 430        # white axis border rows (0 / 40 Hz)
DAY_PX = (PLOT_X1 - PLOT_X0) / 3.0
PX_PER_HOUR = DAY_PX / 24.0
LEGEND_X = 1518                   # colour-bar column
LEGEND_Y_LOW, LEGEND_Y_HIGH = 425, 120   # black end -> white end
BANDS_HZ = (7.83, 14.1, 20.3, 26.4)
BAND_HALF_WIDTH_HZ = 0.8
RECENT_COLS = 10                  # ~30 min at 20.03 px/h

_FIXTURE = os.path.join(os.path.dirname(__file__), "fixtures",
                        "tomsk_schumann_fixture.jpg")
# Last-Modified is absent for this feed; the fixture's data edge is
# 2026-11-14 03:31 UTC (Tomsk local 10:31), recorded for the tests.
FIXTURE_EDGE_UTC = datetime.datetime(2026, 11, 14, 3, 31,
                                     tzinfo=datetime.timezone.utc)


def _freq_to_row(freq_hz: float) -> float:
    return PLOT_Y0 + freq_hz / 40.0 * (PLOT_Y1 - PLOT_Y0)


def _band_rows(freq_hz: float) -> slice:
    y0 = int(_freq_to_row(freq_hz - BAND_HALF_WIDTH_HZ))
    y1 = int(_freq_to_row(freq_hz + BAND_HALF_WIDTH_HZ)) + 1
    return slice(max(y0, PLOT_Y0), min(y1, PLOT_Y1 + 1))


def _validate_layout(img: np.ndarray) -> None:
    if img.shape != (IMG_H, IMG_W, 3):
        raise LayoutError(
            f"tomsk image shape {img.shape} != {(IMG_H, IMG_W, 3)}")
    white = (img[:, :, 0] > 200) & (img[:, :, 1] > 200) & (img[:, :, 2] > 200)
    if white[PLOT_Y0, PLOT_X0:PLOT_X1].mean() < 0.5:
        raise LayoutError("tomsk top axis border missing")
    if white[PLOT_Y0:PLOT_Y1, PLOT_X0].mean() < 0.5:
        raise LayoutError("tomsk left axis border missing")


def _legend(img: np.ndarray) -> np.ndarray:
    lut = legend_lut(img, LEGEND_X, LEGEND_Y_LOW, LEGEND_X, LEGEND_Y_HIGH,
                     n=64, thickness=3)
    # Anchor checks on the sampled bar: black -> blue -> green ->
    # yellow -> white, low to high.
    if lut[0].sum() > 60:
        raise LayoutError("tomsk legend low end is not black")
    if not (lut[16][2] > 150 and lut[16][2] > lut[16][0] + 50):
        raise LayoutError("tomsk legend has no blue step")
    if not (lut[32][1] > 200 and lut[32][1] > lut[32][0] + 50):
        raise LayoutError("tomsk legend has no green step")
    if not (lut[43][0] > 200 and lut[43][1] > 200 and lut[43][2] < 100):
        raise LayoutError("tomsk legend has no yellow step")
    if lut[63].sum() < 600:
        raise LayoutError("tomsk legend high end is not white")
    return lut


def _data_edge_x(img: np.ndarray) -> int:
    """Rightmost data column: mean luminance over plot rows, cols<1440.

    Columns past the edge are black (future time not yet recorded);
    the colour bar starts at x~1500, so the search stops at 1440.
    """
    lum = img[PLOT_Y0:PLOT_Y1, PLOT_X0:1440].mean(axis=2).mean(axis=0)
    nz = np.where(lum > 2)[0]
    if len(nz) == 0:
        raise LayoutError("tomsk plot has no data columns")
    return int(nz[-1] + PLOT_X0)


def _edge_utc(edge_x: int, now: datetime.datetime) -> datetime.datetime:
    """Map the data-edge column to a UTC time (Tomsk local = UTC+7)."""
    block = int((edge_x - PLOT_X0) // DAY_PX)
    block = min(max(block, 0), 2)
    local_now = now + datetime.timedelta(hours=TOMSK_UTC_OFFSET_H)
    local_midnight = local_now.replace(hour=0, minute=0, second=0,
                                       microsecond=0)
    edge_local = (local_midnight
                  - datetime.timedelta(days=2 - block)
                  + datetime.timedelta(
                      hours=(edge_x - (PLOT_X0 + block * DAY_PX))
                      / PX_PER_HOUR))
    return edge_local - datetime.timedelta(hours=TOMSK_UTC_OFFSET_H)


def analyze(img: np.ndarray, image_sha256: str,
            now: datetime.datetime | None = None) -> dict[str, Any]:
    """Pixel analysis of one Tomsk spectrogram.

    With ``now`` given, enforces the freshness cutoff on the data
    edge (raises StaleFeedError); without it (fixture/test analysis)
    the edge age is reported as None.
    """
    _validate_layout(img)
    lut = _legend(img)
    edge_x = _data_edge_x(img)
    age_min: float | None = None
    if now is not None:
        edge_time = _edge_utc(edge_x, now)
        age_min = (now - edge_time).total_seconds() / 60.0
        if age_min > STALE_CUTOFF_MIN:
            raise StaleFeedError(
                f"tomsk_schumann: data edge age {age_min:.1f} min > "
                f"{STALE_CUTOFF_MIN:.0f} min cutoff")
        if age_min < -5.0:
            raise StaleFeedError(
                "tomsk_schumann: data edge is in the future")
    recent_x0 = max(edge_x - RECENT_COLS + 1, PLOT_X0)
    metrics: dict[str, Any] = {
        "image_sha256": image_sha256[:16],
        "data_edge_x": edge_x,
        "data_edge_age_min": (round(age_min, 1) if age_min is not None
                              else None),
        "n_data_columns": int(edge_x - PLOT_X0 + 1),
    }
    for freq in BANDS_HZ:
        rows = _band_rows(freq)
        scale = scale_of(img[rows, PLOT_X0:edge_x + 1], lut)
        colmeans = scale.mean(axis=0)
        recent = scale[:, recent_x0 - PLOT_X0:]
        key = f"band_{str(freq).replace('.', '_')}_hz"
        metrics[key + "_recent"] = round(float(recent.mean()), 3)
        metrics[key + "_p90_72h"] = round(float(np.percentile(colmeans, 90)), 3)
        metrics[key + "_median_72h"] = round(float(np.median(colmeans)), 3)
    whole = scale_of(img[PLOT_Y0:PLOT_Y1, recent_x0:edge_x + 1], lut)
    metrics["elf_recent_mean"] = round(float(whole.mean()), 3)
    return metrics


def summarize(metrics: dict[str, Any]) -> tuple[dict[str, Any], bool]:
    """Relative gate: recent 7.83 Hz band vs its own 72 h p90."""
    flag = (metrics["band_7_83_hz_recent"]
            > metrics["band_7_83_hz_p90_72h"])
    return metrics, bool(flag)


def _load_fixture() -> tuple[np.ndarray, str]:
    with open(_FIXTURE, "rb") as fh:
        data = fh.read()
    return load_rgb(data), sha256_hex(data)


def collect(tomsk_url: str = TOMSK_URL) -> ChannelReading:
    """Collect the latest Tomsk Schumann spectrogram as numbers."""
    offline = False
    note = ""
    try:
        data, _headers = fetch_image(tomsk_url)
        img = load_rgb(data)
        metrics = analyze(img, sha256_hex(data),
                          now=datetime.datetime.now(datetime.timezone.utc))
        metrics, flag = summarize(metrics)
    except Exception as exc:  # noqa: BLE001 - fixture fallback below
        img, sha = _load_fixture()
        metrics = analyze(img, sha)
        metrics, flag = summarize(metrics)
        offline = True
        note = f"offline fixture used ({type(exc).__name__}: {exc})"
    if flag:
        note = (note + " " if note else "") + (
            f"7.83 Hz recent {metrics['band_7_83_hz_recent']} > "
            f"72h p90 {metrics['band_7_83_hz_p90_72h']}")
    return ChannelReading(
        timestamp_utc=utc_now_iso(),
        channel=CHANNEL,
        metrics=metrics,
        anomaly_flag=flag,
        notes=note or "quiet",
        offline=offline,
    )
