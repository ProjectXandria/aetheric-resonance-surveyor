"""Shared helpers for image-only feed channels.

Three feeds (Tomsk Schumann, Cumiana VLF, Cumiana geophone) publish
their data only as rendered spectrogram images -- no numbers, no API.
The honest way to turn such an image into a screening statistic is:

1. Fetch the image (15 s timeout, ``User-Agent: ars/0.1``).
2. Prove it is fresh (HTTP ``Last-Modified`` age, or the position of
   the data's right edge inside the plot for feeds that send no
   ``Last-Modified``). A stale cached image is NOT a channel.
3. Calibrate against the image's OWN legend: sample the colour bar
   the operator drew in the image, in low-to-high order, and map each
   data pixel to its nearest legend colour. That gives a scale
   position (or dB, where the legend is labelled in dB) without
   assuming anything about the palette. Mean luminance is deliberately
   NOT used: these palettes run black -> blue -> cyan -> green ->
   yellow -> orange -> red -> white, and red is dimmer than green, so
   luminance is not monotonic in the plotted quantity.
4. Report a statistic over the most recent window only, with a
   relative gate (recent window vs the image's own history
   distribution), because the absolute calibration of the colour
   scales is unknown and unclaimed.

If Pillow is missing, if the layout changed (geometry/legend
validation fails), or if the image is stale, the channel raises and
its caller falls back to the bundled real-data fixture, labelled
offline. Nothing is ever fabricated.
"""

from __future__ import annotations

import datetime
import hashlib
import urllib.request
from email.utils import parsedate_to_datetime

import numpy as np

USER_AGENT = "ars/0.1"
TIMEOUT_S = 15.0
MAX_IMAGE_BYTES = 2_000_000


class StaleFeedError(RuntimeError):
    """The fetched image is older than the channel's freshness cutoff."""


class LayoutError(RuntimeError):
    """The image layout changed; geometry/legend validation failed."""


def fetch_image(url: str, timeout_s: float = TIMEOUT_S) -> tuple[bytes, dict]:
    """GET an image. Returns (raw bytes, lower-cased response headers)."""
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=timeout_s) as resp:
        if resp.status != 200:
            raise RuntimeError(f"HTTP {resp.status} for {url}")
        data = resp.read(MAX_IMAGE_BYTES + 1)
        if len(data) > MAX_IMAGE_BYTES:
            raise RuntimeError(f"image over {MAX_IMAGE_BYTES} bytes: {url}")
        headers = {k.lower(): v for k, v in resp.headers.items()}
        return data, headers


def load_rgb(data: bytes) -> np.ndarray:
    """Decode image bytes to a float64 HxWx3 RGB array (Pillow-guarded)."""
    try:
        from PIL import Image
    except ImportError as exc:  # noqa: BLE001
        raise RuntimeError(
            "Pillow (PIL) is required for image channels") from exc
    import io
    with Image.open(io.BytesIO(data)) as im:
        return np.asarray(im.convert("RGB")).astype(np.float64)


def sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def parse_http_date(value: str | None) -> datetime.datetime | None:
    """Parse an HTTP date header to an aware UTC datetime, or None."""
    if not value:
        return None
    try:
        dt = parsedate_to_datetime(value)
    except (TypeError, ValueError):
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=datetime.timezone.utc)
    return dt.astimezone(datetime.timezone.utc)


def legend_lut(img: np.ndarray, x0: float, y0: float, x1: float, y1: float,
               n: int = 64, thickness: int = 1) -> np.ndarray:
    """Sample the operator's colour bar, low scale -> high scale.

    Samples ``n`` points along the segment (x0, y0) -> (x1, y1), which
    must run from the LOW end of the legend to the HIGH end. With
    ``thickness`` > 1 the samples are averaged over that many pixels
    perpendicular to the segment (the bars are a few px wide and JPEG
    noise is real). Returns an (n, 3) float array.
    """
    xs = np.linspace(x0, x1, n)
    ys = np.linspace(y0, y1, n)
    dx, dy = x1 - x0, y1 - y0
    length = max(abs(dx), abs(dy), 1.0)
    # unit perpendicular
    px, py = -dy / length, dx / length
    half = thickness // 2
    acc = np.zeros((n, 3), dtype=np.float64)
    count = 0
    for off in range(-half, half + 1):
        xi = np.clip(np.round(xs + px * off).astype(int), 0, img.shape[1] - 1)
        yi = np.clip(np.round(ys + py * off).astype(int), 0, img.shape[0] - 1)
        acc += img[yi, xi]
        count += 1
    return acc / count


def scale_of(pixels: np.ndarray, lut: np.ndarray) -> np.ndarray:
    """Nearest-legend-colour scale position in [0, 1] for each pixel.

    ``pixels`` is (..., 3); returns (...) with 0 = legend low end,
    1 = legend high end. Computed in blocks to bound memory.
    """
    flat = pixels.reshape(-1, 3)
    out = np.empty(flat.shape[0], dtype=np.float64)
    block = 200_000
    for i in range(0, flat.shape[0], block):
        chunk = flat[i:i + block]
        d = ((chunk[:, None, :] - lut[None, :, :]) ** 2).sum(axis=-1)
        out[i:i + block] = d.argmin(axis=1) / (len(lut) - 1)
    return out.reshape(pixels.shape[:-1])


def check_fresh(last_modified: datetime.datetime | None,
                now: datetime.datetime, cutoff_min: float,
                what: str) -> float:
    """Age check on a server timestamp. Returns age in minutes.

    Raises StaleFeedError when the timestamp is missing or older than
    the cutoff.
    """
    if last_modified is None:
        raise StaleFeedError(f"{what}: no Last-Modified header to check")
    age_min = (now - last_modified).total_seconds() / 60.0
    if age_min > cutoff_min:
        raise StaleFeedError(
            f"{what}: Last-Modified age {age_min:.1f} min > "
            f"{cutoff_min:.0f} min cutoff")
    if age_min < -5.0:
        raise StaleFeedError(
            f"{what}: Last-Modified is {abs(age_min):.1f} min in the "
            f"future (clock skew or bad header)")
    return age_min
