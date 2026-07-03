"""
feature_extractor.py
Converts raw DHT announcement events into the 5 feature vectors
consumed by the Ensemble model.

Raw event format (sent by Student 1 DHT on every announce()):
  {
    "relay_id":       "abc123",
    "timestamp":      1712000000.0,
    "ip":             "10.0.1.45",
    "subnet":         "10.0.1",
    "bandwidth_mbps": 120.0,
    "circuit_success": true        ← updated by Student 4 relay feedback
  }

Design: one deque per relay, pruned to a 1-hour sliding window on every
access. Feature computation is O(n) over the window, where n is the
number of events in the last hour (typically small, ≤ a few hundred).
"""

import time
from collections import defaultdict, deque
from typing import Optional

import numpy as np

# ── Configuration ─────────────────────────────────────────────────────────────
WINDOW_SECONDS = 3600   # sliding window size: 1 hour
MIN_EVENTS     = 3      # minimum events needed to compute features

# Global list for bandwidth z-score computation.
# Capped at 10 000 entries to bound memory.
_bw_values: list[float] = []


class RelayBuffer:
    """Per-relay rolling buffer of raw announcement events."""

    def __init__(self, relay_id: str):
        self.relay_id = relay_id
        self.events: deque[dict] = deque()

    def add_event(self, event: dict) -> None:
        self.events.append(event)
        self._prune()

    def _prune(self) -> None:
        """Remove events older than WINDOW_SECONDS."""
        cutoff = time.time() - WINDOW_SECONDS
        while self.events and self.events[0]["timestamp"] < cutoff:
            self.events.popleft()

    def extract_features(self, all_subnet_counts: dict[str, int]) -> Optional[dict]:
        """
        Compute the 5 model features from buffered events.
        Returns None if fewer than MIN_EVENTS are present.
        """
        self._prune()
        if len(self.events) < MIN_EVENTS:
            return None

        timestamps  = [e["timestamp"]    for e in self.events]
        bandwidths  = [e["bandwidth_mbps"] for e in self.events]
        successes   = [e.get("circuit_success", True) for e in self.events]
        subnet      = self.events[-1]["subnet"]

        # Feature 1 — announce_rate (announcements per hour)
        window_dur   = max(timestamps[-1] - timestamps[0], 1.0)
        announce_rate = len(self.events) / (window_dur / 3600)

        # Feature 2 — uptime_variance (normalised std of inter-announce gaps)
        if len(timestamps) >= 2:
            gaps = np.diff(sorted(timestamps))
            uptime_variance = min(float(np.std(gaps)) / 3600.0, 1.0)
        else:
            uptime_variance = 0.0

        # Feature 3 — bandwidth_z_score
        mean_bw = float(np.mean(bandwidths))
        if len(_bw_values) >= 10:
            g_mean = float(np.mean(_bw_values))
            g_std  = float(np.std(_bw_values)) or 1.0
            bandwidth_z_score = (mean_bw - g_mean) / g_std
        else:
            bandwidth_z_score = 0.0

        # Feature 4 — subnet_peer_count (exclude self)
        subnet_peer_count = all_subnet_counts.get(subnet, 1) - 1

        # Feature 5 — circuit_failure_rate
        circuit_failure_rate = 1.0 - (sum(successes) / len(successes))

        return {
            "relay_id":             self.relay_id,
            "announce_rate":        round(announce_rate,        3),
            "uptime_variance":      round(uptime_variance,      4),
            "bandwidth_z_score":    round(bandwidth_z_score,    4),
            "subnet_peer_count":    subnet_peer_count,
            "circuit_failure_rate": round(circuit_failure_rate, 4),
        }


class FeatureExtractor:
    """
    Singleton manager for all per-relay buffers.
    Thread-safety note: Python's GIL protects the dict/deque mutations
    for single-process deployments. For multi-worker setups, add a lock.
    """

    def __init__(self):
        self._buffers:    dict[str, RelayBuffer]  = {}
        self._subnet_map: dict[str, set[str]]     = defaultdict(set)

    def ingest_event(self, relay_id: str, event: dict) -> None:
        """
        Buffer one raw DHT announcement event.
        Also updates the global bandwidth list for z-score computation.
        """
        _bw_values.append(event["bandwidth_mbps"])
        if len(_bw_values) > 10_000:
            _bw_values.pop(0)

        self._subnet_map[event["subnet"]].add(relay_id)

        if relay_id not in self._buffers:
            self._buffers[relay_id] = RelayBuffer(relay_id)
        self._buffers[relay_id].add_event(event)

    def get_features(self, relay_id: str) -> Optional[dict]:
        if relay_id not in self._buffers:
            return None
        counts = {s: len(ids) for s, ids in self._subnet_map.items()}
        return self._buffers[relay_id].extract_features(counts)

    def get_all_features(self) -> list[dict]:
        counts = {s: len(ids) for s, ids in self._subnet_map.items()}
        results = []
        for buf in self._buffers.values():
            f = buf.extract_features(counts)
            if f:
                results.append(f)
        return results

    def cleanup_stale_relays(self) -> list[str]:
        """Remove relays whose event window has fully expired."""
        stale = [rid for rid, buf in self._buffers.items()
                 if len(buf.events) == 0]
        for rid in stale:
            del self._buffers[rid]
        return stale


# Module-level singleton imported by app.py
extractor = FeatureExtractor()
