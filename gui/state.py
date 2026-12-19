"""Small helpers for Streamlit session state and reproducible run caching."""

from __future__ import annotations

import hashlib
import json
from typing import Any


def config_hash(config: dict[str, Any]) -> str:
    """Return a stable SHA-256 identifier for a JSON-compatible scenario."""
    raw = json.dumps(config, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def run_cache_key(config: dict[str, Any], protocol: str, seed: int) -> tuple[str, str, int]:
    """Build the session cache key from config, protocol, and RNG seed."""
    return config_hash(config), protocol, int(seed)


def initialize_state(st: Any) -> None:
    """Initialize per-session run cache and last-run selection."""
    st.session_state.setdefault("satcom_run_cache", {})
    st.session_state.setdefault("satcom_last_run", None)
