"""Tests for the Gungnir broadcast adapters (staged, dry-run only).

Covers: broadcast_stream to a local mock Icecast server (byte-identical
receipt, no encode in dry-run), broadcast_atlas payload shape (17 ms
spacing, <=16 packets, interval >=60 s) with a mocked HTTP POST, ethics
gate enforcement on both transmit paths, refusal on missing/incomplete
authorization and on a non-controlled Atlas target, and the honest
rf / transducer stubs. No real network anywhere: the Icecast endpoint
is a localhost mock server in this file, and the Atlas POST is mocked
by default (a recording fake is injected where the call is asserted).
"""

import hashlib
import json
import os
import socket
import sys
import tempfile
import threading

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

import pytest

from ars_core import gungnir
from ars_core.gungnir import (
    GungnirRefusal, NotConnectedError,
    broadcast_atlas, broadcast_stream, build_atlas_measurement,
    calculate_phase_inverted_counter, synthesize_phase_inverted_counter,
)


def _op1_components():
    return [dict(c) for c in gungnir.OP1_COMPONENTS]


def _counter(components=None):
    return calculate_phase_inverted_counter(
        components if components is not None else _op1_components())


def _auth(**overrides):
    auth = {
        "target": {
            "node_channel": (
                "harmonic_stack recurrence stream (Survey baseline "
                "journal 102658d5)"),
            "baseline_pass_id": "d83f257e98bd",
        },
        "dissonance_evidence": {"fundamental_hz": 58.3,
                                "measured": True},
        "counter_spec": None,  # filled by caller
        "authorized_by": "user tapped 'Yes, Gungnir too' 2026-11-29",
        "scope": "broadcast dry-run only",
    }
    auth.update(overrides)
    return auth


def _auth_with_counter(**overrides):
    auth = _auth(**overrides)
    if auth.get("counter_spec") is None:
        auth["counter_spec"] = _counter()
    return auth


def _ledger_lines(td):
    path = os.path.join(td, "ledger.jsonl")
    if not os.path.exists(path):
        return []
    with open(path, encoding="utf-8") as fh:
        return [json.loads(line) for line in fh if line.strip()]


def _counter_wav(td, duration_s=1.0):
    counter = _counter()
    wav = os.path.join(td, "counter.wav")
    synthesize_phase_inverted_counter(counter, wav, duration_s=duration_s)
    return wav, counter


# --- local mock Icecast server --------------------------------------------

class MockIcecast:
    """A minimal Icecast source endpoint: accepts one SOURCE request,
    records the header + body bytes, answers 200 OK."""

    def __init__(self):
        self.received_body = None
        self.received_header = None
        self._sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self._sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self._sock.bind(("127.0.0.1", 0))
        self.port = self._sock.getsockname()[1]
        self._sock.listen(1)
        self._thread = threading.Thread(target=self._serve, daemon=True)

    def __enter__(self):
        self._thread.start()
        return self

    def __exit__(self, *exc):
        try:
            self._sock.close()
        except OSError:
            pass
        self._thread.join(timeout=5)
        return False

    def _serve(self):
        try:
            conn, _ = self._sock.accept()
        except OSError:
            return
        with conn:
            conn.settimeout(10)
            buf = b""
            while b"\r\n\r\n" not in buf:
                chunk = conn.recv(4096)
                if not chunk:
                    break
                buf += chunk
            header, _, body = buf.partition(b"\r\n\r\n")
            self.received_header = header.decode("utf-8", "replace")
            while True:
                try:
                    chunk = conn.recv(65536)
                except socket.timeout:
                    break
                if not chunk:
                    break
                body += chunk
            self.received_body = body
            conn.sendall(b"HTTP/1.0 200 OK\r\n\r\n")


def _free_port():
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()
    return port


# --- broadcast_stream: dry-run ---------------------------------------------

def test_stream_dry_run_byte_identical():
    with tempfile.TemporaryDirectory() as td:
        gungnir.LEDGER_PATH = os.path.join(td, "ledger.jsonl")
        wav, counter = _counter_wav(td)
        with open(wav, "rb") as fh:
            sent = fh.read()
        with MockIcecast() as mock:
            record = broadcast_stream(
                wav,
                {"host": "127.0.0.1", "port": mock.port,
                 "mountpoint": "/gungnir.ogg",
                 "source_password": "test-password"},
                authorization=_auth_with_counter(),
                counter_spec=counter)
        assert mock.received_body == sent
        assert record["bytes_sent"] == len(sent)
        assert record["wav_sha256"] == hashlib.sha256(sent).hexdigest()
        assert "SOURCE /gungnir.ogg HTTP/1.0" in mock.received_header
        assert "Authorization: Basic" in mock.received_header
        assert "test-password" not in json.dumps(record)
        assert "200 OK" in record["icecast_response"]
        assert record["outcome"] == "broadcast_stream_dry_run"
        assert record["mode"] == "BROADCAST DRY-RUN ONLY"
        assert "NOT counter-resonance delivery" in record["label"]
        assert "NO encode performed" in record["encoding"]
        lines = _ledger_lines(td)
        assert len(lines) == 1
        assert lines[0]["outcome"] == "broadcast_stream_dry_run"
        assert lines[0]["endpoint"]["host"] == "127.0.0.1"


def test_stream_refuses_missing_authorization():
    with tempfile.TemporaryDirectory() as td:
        gungnir.LEDGER_PATH = os.path.join(td, "ledger.jsonl")
        wav, counter = _counter_wav(td)
        with MockIcecast() as mock:
            endpoint = {"host": "127.0.0.1", "port": mock.port,
                        "mountpoint": "/gungnir.ogg",
                        "source_password": "x"}
            with pytest.raises(GungnirRefusal):
                broadcast_stream(wav, endpoint, authorization=None,
                                 counter_spec=counter)
            with pytest.raises(GungnirRefusal):
                broadcast_stream(wav, endpoint, authorization={},
                                 counter_spec=counter)
        lines = _ledger_lines(td)
        assert len(lines) == 2
        assert all(l["outcome"].startswith("refused_") for l in lines)
        # nothing reached the mock server
        assert mock.received_body is None


def test_stream_refuses_incomplete_authorization():
    with tempfile.TemporaryDirectory() as td:
        gungnir.LEDGER_PATH = os.path.join(td, "ledger.jsonl")
        wav, counter = _counter_wav(td)
        with MockIcecast() as mock:
            endpoint = {"host": "127.0.0.1", "port": mock.port,
                        "mountpoint": "/gungnir.ogg",
                        "source_password": "x"}
            # no authorized_by
            auth = _auth_with_counter()
            del auth["authorized_by"]
            with pytest.raises(GungnirRefusal, match="authorization"):
                broadcast_stream(wav, endpoint, authorization=auth,
                                 counter_spec=counter)
            # auth without counter_spec (R8: gate must not trust a
            # spec the authorization does not itself carry)
            auth = _auth()
            with pytest.raises(GungnirRefusal, match="counter_spec"):
                broadcast_stream(wav, endpoint, authorization=auth,
                                 counter_spec=counter)
            # local-synthesis scope does NOT authorize a transmission
            auth = _auth_with_counter(scope="local synthesis only")
            with pytest.raises(GungnirRefusal, match="authorization"):
                broadcast_stream(wav, endpoint, authorization=auth,
                                 counter_spec=counter)
        assert mock.received_body is None
        assert len(_ledger_lines(td)) == 3


def test_stream_refuses_live_and_non_local():
    with tempfile.TemporaryDirectory() as td:
        gungnir.LEDGER_PATH = os.path.join(td, "ledger.jsonl")
        wav, counter = _counter_wav(td)
        auth = _auth_with_counter()
        with pytest.raises(GungnirRefusal, match="live transmission"):
            broadcast_stream(wav, {"host": "127.0.0.1", "port": 8000,
                                   "mountpoint": "/x",
                                   "source_password": "x"},
                             authorization=auth, counter_spec=counter,
                             dry_run=False)
        with pytest.raises(GungnirRefusal, match="non-local"):
            broadcast_stream(wav, {"host": "caster.fm", "port": 8000,
                                   "mountpoint": "/x",
                                   "source_password": "x"},
                             authorization=auth, counter_spec=counter)
        lines = _ledger_lines(td)
        assert len(lines) == 2
        assert all(l["outcome"] == "refused_broadcast" for l in lines)


def test_stream_refuses_unreachable_local_endpoint():
    with tempfile.TemporaryDirectory() as td:
        gungnir.LEDGER_PATH = os.path.join(td, "ledger.jsonl")
        wav, counter = _counter_wav(td)
        with pytest.raises(GungnirRefusal, match="failed"):
            broadcast_stream(
                wav, {"host": "127.0.0.1", "port": _free_port(),
                      "mountpoint": "/x", "source_password": "x"},
                authorization=_auth_with_counter(),
                counter_spec=counter)
        lines = _ledger_lines(td)
        assert len(lines) == 1
        assert lines[0]["outcome"] == "refused_broadcast"


# --- broadcast_atlas: dry-run ----------------------------------------------

def test_atlas_dry_run_payload_shape():
    with tempfile.TemporaryDirectory() as td:
        gungnir.LEDGER_PATH = os.path.join(td, "ledger.jsonl")
        calls = []

        def fake_post(url, payload):
            calls.append((url, payload))
            return {"mocked": False, "status_code": 200,
                    "measurement_id": 12345}

        record = broadcast_atlas(
            "203.0.113.1", authorization=_auth_with_counter(),
            counter_spec=_counter(), probes=1, interval_s=60,
            packets=16, controlled_infrastructure=True,
            http_post=fake_post)
        assert len(calls) == 1
        url, payload = calls[0]
        assert url == gungnir.ATLAS_API_URL
        definition = payload["definitions"][0]
        assert definition["type"] == "ping"
        assert definition["target"] == "203.0.113.1"
        assert definition["packets"] == 16
        assert definition["packet_interval"] == 17
        assert payload["interval"] == 60
        assert payload["probes"][0]["requested"] == 1
        assert record["outcome"] == "broadcast_atlas_dry_run"
        assert record["mode"] == "BROADCAST DRY-RUN ONLY"
        assert record["measurement_summary"]["burst_duration_s"] == \
            pytest.approx(0.272, abs=0.001)
        # 1 probe @ 60 s: 1440 measurements/day x 3 credits
        assert record["measurement_summary"][
            "estimated_credits_per_day"] == 4320
        assert "NOT a wave" in record["label"]
        assert "Terms of Use NOT yet verified" in record["tos_caveat"]
        lines = _ledger_lines(td)
        assert len(lines) == 1
        assert lines[0]["outcome"] == "broadcast_atlas_dry_run"


def test_atlas_default_transport_makes_no_network_call():
    with tempfile.TemporaryDirectory() as td:
        gungnir.LEDGER_PATH = os.path.join(td, "ledger.jsonl")
        record = broadcast_atlas(
            {"address": "203.0.113.1", "controlled": True},
            authorization=_auth_with_counter(),
            counter_spec=_counter())
        assert record["http_response"]["mocked"] is True
        assert record["http_response"]["measurement_id"] is None
        assert "no credits spent" in record["transmission"]
        assert record["payload"]["definitions"][0]["packets"] == 16
        assert record["payload"]["definitions"][0][
            "packet_interval"] == 17


def test_atlas_refuses_non_controlled_target():
    with tempfile.TemporaryDirectory() as td:
        gungnir.LEDGER_PATH = os.path.join(td, "ledger.jsonl")
        auth = _auth_with_counter()
        counter = _counter()
        # bare address, no control flag (default)
        with pytest.raises(GungnirRefusal, match="not.*control"):
            broadcast_atlas("8.8.8.8", authorization=auth,
                            counter_spec=counter)
        # placeholder default target, no flag
        with pytest.raises(GungnirRefusal, match="not.*control"):
            broadcast_atlas(None, authorization=auth,
                            counter_spec=counter)
        # explicit controlled=False
        with pytest.raises(GungnirRefusal, match="not.*control"):
            broadcast_atlas({"address": "203.0.113.1", "controlled": False},
                            authorization=auth, counter_spec=counter,
                            controlled_infrastructure=False)
        lines = _ledger_lines(td)
        assert len(lines) == 3
        assert all(l["outcome"] == "refused_broadcast" for l in lines)


def test_atlas_refuses_missing_or_incomplete_authorization():
    with tempfile.TemporaryDirectory() as td:
        gungnir.LEDGER_PATH = os.path.join(td, "ledger.jsonl")
        counter = _counter()
        with pytest.raises(GungnirRefusal):
            broadcast_atlas("203.0.113.1", authorization=None,
                            counter_spec=counter,
                            controlled_infrastructure=True)
        auth = _auth_with_counter()
        del auth["authorized_by"]
        with pytest.raises(GungnirRefusal, match="authorization"):
            broadcast_atlas("203.0.113.1", authorization=auth,
                            counter_spec=counter,
                            controlled_infrastructure=True)
        auth = _auth_with_counter(scope="local synthesis only")
        with pytest.raises(GungnirRefusal, match="authorization"):
            broadcast_atlas("203.0.113.1", authorization=auth,
                            counter_spec=counter,
                            controlled_infrastructure=True)
        assert len(_ledger_lines(td)) == 3


def test_atlas_refuses_live():
    with tempfile.TemporaryDirectory() as td:
        gungnir.LEDGER_PATH = os.path.join(td, "ledger.jsonl")
        with pytest.raises(GungnirRefusal, match="live"):
            broadcast_atlas("203.0.113.1",
                            authorization=_auth_with_counter(),
                            counter_spec=_counter(),
                            controlled_infrastructure=True, dry_run=False)
        assert len(_ledger_lines(td)) == 1


@pytest.mark.parametrize("bad_kwargs", [
    {"packets": 17},
    {"packets": 0},
    {"interval_s": 30},
    {"packet_interval_ms": 1},
    {"packet_interval_ms": 30001},
    {"probes": 0},
    {"probes": 501},
])
def test_atlas_builder_rejects_out_of_range(bad_kwargs):
    with pytest.raises(GungnirRefusal):
        build_atlas_measurement("203.0.113.1", _counter(), **bad_kwargs)


# --- dispatcher + honest stubs ----------------------------------------------

def test_dispatcher_routes_stream_and_atlas():
    with tempfile.TemporaryDirectory() as td:
        gungnir.LEDGER_PATH = os.path.join(td, "ledger.jsonl")
        wav, counter = _counter_wav(td)
        with MockIcecast() as mock:
            record = gungnir.broadcast(
                "stream", wav,
                {"host": "127.0.0.1", "port": mock.port,
                 "mountpoint": "/gungnir.ogg", "source_password": "x"},
                authorization=_auth_with_counter(),
                counter_spec=counter)
        assert record["outcome"] == "broadcast_stream_dry_run"
        assert mock.received_body is not None
        record = gungnir.broadcast(
            "atlas", "203.0.113.1",
            authorization=_auth_with_counter(),
            counter_spec=_counter(), controlled_infrastructure=True)
        assert record["outcome"] == "broadcast_atlas_dry_run"


@pytest.mark.parametrize("fn, fragment", [
    (gungnir.broadcast_rf, "Part 15"),
    (gungnir.broadcast_transducer, "58.3 Hz"),
    (gungnir.broadcast_backbone, "broadcast_atlas"),
])
def test_honest_stubs_record_reason_and_unblocker(fn, fragment):
    with pytest.raises(NotConnectedError, match="no actuator connected"):
        fn()
    with pytest.raises(NotConnectedError, match=fragment):
        fn()


def test_dispatcher_still_refuses_unknown_adapter():
    with pytest.raises(NotConnectedError, match="no actuator connected"):
        gungnir.broadcast("mystery")
