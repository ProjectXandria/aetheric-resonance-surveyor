"""IBM Quantum decoherence channel (PHY-003, Heimdall Fundamental
Physics Array).

METRIC DEFINITION (explicit -- read this before using the numbers):
"decoherence" here is the per-QPU calibration snapshot from the IBM
Quantum Compute (formerly Qiskit Runtime) API: for each backend the
median T1 (energy-relaxation time, microseconds) and median T2
(dephasing time, microseconds) across its qubits, plus the median
readout error and median two-qubit gate error, all taken from the
latest published backend properties. T1/T2 are the standard
characterisation numbers: a qubit in |1> decays with time constant
T1; a superposition loses phase coherence with time constant T2.
Shorter T2 / higher error = noisier QPU at last calibration.

What it is NOT: not a live ambient-quantum-field measurement, not a
real-time fluctuation monitor (properties update only when IBM runs
periodic benchmarking/characterisation jobs), and NOT
error-correction rates -- no public per-job quantum-error-correction
feed exists. The spec's "error correction rates on geographically
separated QPUs" has no public endpoint; per-backend calibration is
the closest reachable quantity, and the reading says so.

AUTH (verified 2026-11-29 against IBM's docs): every backend /
properties endpoint requires an account. The IBM Quantum Platform
API token (free account at https://quantum.cloud.ibm.com) is
required; QiskitRuntimeService documents the token as required for
any non-local channel and reads it from the QISKIT_IBM_TOKEN
environment variable. There is no unauthenticated public feed of
backend properties. The token path below uses the documented
Runtime API surface (GET /backends, GET /backends/{id}/properties,
base https://quantum.cloud.ibm.com/api/v1 -- the default URL the
qiskit-ibm-runtime resolver rewrites to) with plain urllib; no
Qiskit SDK is needed for two GETs. qiskit 2.6.2 and
qiskit-ibm-runtime 0.52.1 are installable from PyPI (verified via
pip index, 2026-11-29) but are NOT installed here and are not
required by this client.

TOKEN HANDLING: the token is read ONLY from the environment
(IBM_QUANTUM_TOKEN first, QISKIT_IBM_TOKEN as the qiskit-standard
alias) or an explicit call argument. It is never hardcoded, never
requested from the user by this module, and never written to any
metric, note, log or file.

BLOCKER (stated, not a failure): without a token this channel is
offline=True with the exact reason. With a token, the token path
has NOT been exercised live in this sandbox (no token was
available), so a 401/403 on first use means the token form or
instance is wrong and the reading will record the exact HTTP
status rather than fabricate values.

Screening: none -- anomaly_flag is always False by design. These
are calibration snapshots, not a detection input; they feed no
tier rule.
"""

from __future__ import annotations

import json
import os
import statistics
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Optional

from . import ChannelReading, utc_now_iso

CHANNEL = "ibm_quantum"
RUNTIME_BASE = "https://quantum.cloud.ibm.com/api/v1"
TOKEN_ENVS = ("IBM_QUANTUM_TOKEN", "QISKIT_IBM_TOKEN")
TOKEN_URL = "https://quantum.cloud.ibm.com/account"
TIMEOUT_S = 15.0
READ_CAP = 2_000_000
MAX_BACKENDS = 3
# Two-qubit gates whose gate_error parameters count as the 2Q error.
TWO_Q_GATES = ("cz", "cx", "ecr", "zz", "rzz")


def _token_from_env() -> Optional[str]:
    for name in TOKEN_ENVS:
        value = os.environ.get(name)
        if value:
            return value
    return None


def _get_json(url: str, token: str) -> Any:
    req = urllib.request.Request(url, headers={
        "User-Agent": "ars/0.1",
        "Authorization": f"Bearer {token}",
        "IBM-API-Version": "2024-01-01",
        "Accept": "application/json",
    })
    with urllib.request.urlopen(req, timeout=TIMEOUT_S) as resp:
        return json.loads(resp.read(READ_CAP).decode("utf-8", "replace"))


def _http_error_detail(exc: Exception) -> str:
    if isinstance(exc, urllib.error.HTTPError):
        try:
            body = exc.read(500).decode("utf-8", "replace")
        except Exception:  # noqa: BLE001 - body unreadable, keep status
            body = ""
        return f"HTTP {exc.code}: {body[:200]}"
    return f"{type(exc).__name__}: {exc}"


def _float_or_none(value: Any) -> Optional[float]:
    try:
        if value is None:
            return None
        return float(value)
    except (TypeError, ValueError):
        return None


def _summarize_properties(name: str, props: dict[str, Any]
                          ) -> dict[str, Any]:
    """Reduce a backend-properties payload to median T1/T2 + errors."""
    t1_us, t2_us, readout = [], [], []
    for qubit in props.get("qubits") or []:
        params = {}
        for entry in qubit if isinstance(qubit, list) else []:
            if isinstance(entry, dict) and "name" in entry:
                params[entry["name"]] = entry.get("value")
        t1 = _float_or_none(params.get("T1"))
        t2 = _float_or_none(params.get("T2"))
        ro = _float_or_none(params.get("readout_error"))
        # BackendProperties T1/T2 are in seconds; report microseconds.
        if t1 is not None:
            t1_us.append(t1 * 1e6)
        if t2 is not None:
            t2_us.append(t2 * 1e6)
        if ro is not None:
            readout.append(ro)
    gate_err = []
    for gate in props.get("gates") or []:
        if not isinstance(gate, dict):
            continue
        if str(gate.get("gate", "")).lower() not in TWO_Q_GATES:
            continue
        for param in gate.get("parameters") or []:
            if isinstance(param, dict) \
                    and param.get("name") == "gate_error":
                err = _float_or_none(param.get("value"))
                if err is not None:
                    gate_err.append(err)

    def _med(values: list[float]) -> Optional[float]:
        return round(statistics.median(values), 4) if values else None

    return {
        "name": name,
        "n_qubits": len(props.get("qubits") or []),
        "t1_median_us": _med(t1_us),
        "t2_median_us": _med(t2_us),
        "readout_error_median": _med(readout),
        "gate_error_2q_median": _med(gate_err),
        "last_update": props.get("last_update_date"),
    }


def _summarize_backends(backends: Any) -> list[dict[str, Any]]:
    """Normalise the /backends payload to a list of backend dicts."""
    if isinstance(backends, dict):
        backends = backends.get("backends") or []
    if not isinstance(backends, list):
        return []
    out = []
    for entry in backends:
        if not isinstance(entry, dict):
            continue
        name = entry.get("name") or entry.get("backend_name")
        if not name:
            continue
        out.append({"name": name,
                    "simulator": bool(entry.get("simulator", False)),
                    "status": entry.get("status")})
    return out


def collect(token: Optional[str] = None,
            runtime_base: str = RUNTIME_BASE,
            max_backends: int = MAX_BACKENDS) -> ChannelReading:
    """Report QPU calibration (T1/T2, error rates) or honest offline."""
    token = token or _token_from_env()
    if not token:
        return ChannelReading(
            timestamp_utc=utc_now_iso(), channel=CHANNEL,
            metrics={"backends": [], "n_backends": 0,
                     "error": "requires IBM Quantum API token — "
                              "not provided",
                     "token_env": "IBM_QUANTUM_TOKEN "
                                  "(or QISKIT_IBM_TOKEN)",
                     "token_url": TOKEN_URL},
            anomaly_flag=False,
            notes=("Offline: IBM Quantum backend properties require "
                   "an IBM Quantum API token — not provided. Set "
                   "IBM_QUANTUM_TOKEN (or QISKIT_IBM_TOKEN) in the "
                   "environment to enable the token path; no token "
                   "is hardcoded or requested here. No QPU data in "
                   "this reading (no fabrication)."),
            offline=True)
    try:
        backends = _summarize_backends(
            _get_json(f"{runtime_base}/backends", token))
        live = [b for b in backends if not b["simulator"]]
        chosen = live[:max_backends]
        if not chosen:
            raise RuntimeError("backend list empty or all simulators")
        summaries = []
        for backend in chosen:
            props = _get_json(
                f"{runtime_base}/backends/"
                f"{urllib.parse.quote(backend['name'], safe='')}"
                "/properties", token)
            if isinstance(props, dict):
                summaries.append(_summarize_properties(
                    backend["name"], props))
        if not summaries:
            raise RuntimeError("no backend properties returned")
        t2s = [s["t2_median_us"] for s in summaries
               if s["t2_median_us"] is not None]
        return ChannelReading(
            timestamp_utc=utc_now_iso(), channel=CHANNEL,
            metrics={"backends": summaries,
                     "n_backends": len(summaries),
                     "min_median_t2_us": min(t2s) if t2s else None,
                     "source": "ibm-quantum-runtime-api"},
            anomaly_flag=False,
            notes=("IBM Quantum calibration snapshot: "
                   + "; ".join(
                       f"{s['name']} T1 {s['t1_median_us']}us T2 "
                       f"{s['t2_median_us']}us readout "
                       f"{s['readout_error_median']} 2Q-gate "
                       f"{s['gate_error_2q_median']}"
                       for s in summaries)
                   + ". Median T1/T2 + error rates at last "
                     "calibration; NOT a live ambient-field "
                     "measurement and NOT error-correction rates. "
                     "No screening gate; feeds no tier rule."),
            offline=False)
    except Exception as exc:  # noqa: BLE001 - record the failure exactly
        return ChannelReading(
            timestamp_utc=utc_now_iso(), channel=CHANNEL,
            metrics={"backends": [], "n_backends": 0,
                     "error": _http_error_detail(exc),
                     "source": "ibm-quantum-runtime-api"},
            anomaly_flag=False,
            notes=("IBM Quantum Runtime API call failed "
                   f"({_http_error_detail(exc)}); no QPU data in "
                   "this reading (no fabrication). If this is a "
                   "401/403, the token form or instance is wrong."),
            offline=True)
