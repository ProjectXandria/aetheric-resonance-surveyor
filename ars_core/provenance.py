"""Broadcaster-declared provenance for public-radio captures.

The radio and harmonic channels screen *spectra*. Spectra can say "this
looks like music"; they cannot confirm origin. Confirmation needs an
independent source: the broadcaster's own declaration of what it was
playing at capture time.

Internet radio streams (Icecast/Shoutcast) carry exactly that: ICY
metadata. When a client sends ``Icy-MetaData: 1``, the server interleaves
a ``StreamTitle='...'`` block into the audio every ``icy-metaint`` bytes.
That title is the station identifying its own content -- the closest
thing a stream has to a playlist entry, published by the source itself.

Second source (added 2026-11-12, user-authorized): SomaFM publishes its
own song log at ``somafm.com/songs/groovesalad.xml`` -- the last ~17
tracks with start times. When the ICY feed is silent for a SomaFM
capture, the song log is consulted as a fallback: it names the track
playing at capture time from the station's own published record. A
song-log declaration is recorded distinctly
(``broadcaster_declared_songlog``) so it is never confused with an ICY
declaration, and it can only name tracks inside the log's window -- if
capture time predates the earliest logged start, it returns None.

This module fetches that declaration. It returns ``None`` whenever the
stream declares nothing (no ICY support, no title in the block, network
failure). ``None`` is meaningful: the flagged content is then
UNACCOUNTED -- the mundane explanation has not been confirmed, and the
reading must say so instead of quietly assuming broadcast content.

Calibration: a declared title corroborates that the broadcaster was
playing identified human content during the capture window. It does not
prove that every spectral feature came from that content. An undeclared
capture proves nothing either -- plenty of legitimate streams send no
metadata. Both states are recorded verbatim; the interpretation stays
with the falsification protocol.
"""

from __future__ import annotations

import datetime as _dt
import re
import xml.etree.ElementTree as _ET
from typing import Optional

try:
    import requests
except Exception:  # pragma: no cover
    requests = None

_TITLE_RE = re.compile(r"StreamTitle='(.*?)';", re.DOTALL)

# SomaFM Groove Salad's published song log (last ~17 tracks, start times).
SOMAFM_SONGLOG_URL = "https://somafm.com/songs/groovesalad.xml"
SOMAFM_SONGLOG_STATION = "SomaFM Groove Salad"


def parse_icy_block(block: bytes) -> Optional[str]:
    """Extract StreamTitle from one ICY metadata block (or None)."""
    if not block:
        return None
    raw = block.rstrip(b"\x00")
    try:
        text = raw.decode("utf-8")  # many broadcasters send UTF-8 titles
    except UnicodeDecodeError:
        text = raw.decode("latin-1", errors="replace")  # ICY's nominal charset
    m = _TITLE_RE.search(text)
    if not m:
        return None
    title = m.group(1).strip()
    return title or None


def _read_exactly(raw, n: int) -> bytes:
    """Read up to ``n`` bytes from a raw stream, tolerating short reads."""
    buf = bytearray()
    while len(buf) < n:
        chunk = raw.read(n - len(buf))
        if not chunk:
            break
        buf.extend(chunk)
    return bytes(buf)


def fetch_now_playing(url: str, timeout: float = 8.0) -> Optional[str]:
    """The stream's broadcaster-declared current title, or None.

    Opens the stream with ICY metadata enabled, skips ``icy-metaint``
    audio bytes, and parses the first metadata block. Any failure --
    no requests library, HTTP error, no ICY support, empty title --
    returns None (undeclared), never an exception and never a guess.
    """
    if requests is None:
        return None
    try:
        resp = requests.get(
            url,
            headers={"User-Agent": "ARS/5.0 (research instrument)",
                     "Icy-MetaData": "1",
                     "Accept-Encoding": "identity"},
            stream=True, timeout=timeout)
        try:
            resp.raise_for_status()
            metaint = resp.headers.get("icy-metaint")
            if not metaint:
                return None
            metaint = int(metaint)
            if len(_read_exactly(resp.raw, metaint)) < metaint:
                return None
            length_byte = _read_exactly(resp.raw, 1)
            if not length_byte:
                return None
            block_len = length_byte[0] * 16
            if block_len == 0:
                return None
            block = _read_exactly(resp.raw, block_len)
            return parse_icy_block(block)
        finally:
            resp.close()
    except Exception:
        return None


def provenance_status(now_playing: Optional[str]) -> str:
    """One-word provenance state for a capture."""
    return "broadcaster_declared" if now_playing else "undeclared"


# --------------------------------------------------------------------------
# SomaFM song-log fallback (ICY silent -> station's own published log)
# --------------------------------------------------------------------------

def parse_somafm_songlog(xml_bytes: bytes,
                         at: Optional[_dt.datetime] = None) -> Optional[str]:
    """Track playing at ``at`` from SomaFM's song-log XML, or None.

    Pure function (no network): ``<song>`` entries carry a ``<date>``
    epoch start time, ``<artist>`` and ``<title>``. Returns
    ``"Artist - Title"`` for the last song whose start is <= ``at``
    (now, UTC, when ``at`` is None). Returns None when the log is
    unparsable, empty, or ``at`` predates the earliest logged start --
    the log only keeps the last ~17 tracks, so an old capture time
    cannot be resolved from it, and that must stay None, never a guess.
    """
    if not xml_bytes:
        return None
    if at is None:
        at = _dt.datetime.now(_dt.timezone.utc)
    if at.tzinfo is None:
        at = at.replace(tzinfo=_dt.timezone.utc)
    try:
        root = _ET.fromstring(xml_bytes)
    except Exception:
        return None
    best: Optional[tuple[float, str]] = None
    for song in root.findall("song"):
        try:
            start = float(song.findtext("date") or "")
        except (TypeError, ValueError):
            continue
        if start > at.timestamp():
            continue
        artist = (song.findtext("artist") or "").strip()
        title = (song.findtext("title") or "").strip()
        if not artist or not title:
            continue
        label = f"{artist} - {title}"
        if best is None or start > best[0]:
            best = (start, label)
    return best[1] if best else None


def fetch_somafm_songlog_title(at: Optional[_dt.datetime] = None,
                               timeout: float = 8.0) -> Optional[str]:
    """The SomaFM song log's track for ``at`` (now if omitted), or None.

    Network wrapper around :func:`parse_somafm_songlog`. Any failure --
    no requests library, HTTP error, unparsable XML, ``at`` outside the
    log's window -- returns None (undeclared), never an exception.
    """
    if requests is None:
        return None
    try:
        resp = requests.get(
            SOMAFM_SONGLOG_URL,
            headers={"User-Agent": "ARS/5.0 (research instrument)"},
            timeout=timeout)
        resp.raise_for_status()
        return parse_somafm_songlog(resp.content, at)
    except Exception:
        return None


def resolve_now_playing(url: str, stream_name: str,
                        at: Optional[_dt.datetime] = None
                        ) -> tuple[Optional[str], str]:
    """Broadcaster-declared title for a capture, with source named.

    Returns ``(title, source)`` where source is one of:

    * ``"icy"`` -- ICY StreamTitle (primary, live metadata);
    * ``"songlog"`` -- SomaFM's published song log, used only when ICY
      is silent *and* the stream is SomaFM Groove Salad;
    * ``"undeclared"`` -- neither source named anything.

    ICY is always tried first; the song log never overrides a live ICY
    title. Callers record the source in ``metrics["provenance"]`` as
    ``"broadcaster_declared"`` (icy), ``"broadcaster_declared_songlog"``
    (songlog), or ``"undeclared"``.
    """
    title = fetch_now_playing(url)
    if title:
        return title, "icy"
    if stream_name == SOMAFM_SONGLOG_STATION:
        title = fetch_somafm_songlog_title(at)
        if title:
            return title, "songlog"
    return None, "undeclared"
