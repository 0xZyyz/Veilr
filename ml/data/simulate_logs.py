"""
data/simulate_logs.py
Generates synthetic DHT announcement logs for training and testing.

Profiles:
  normal   — healthy relay, stable bandwidth, low announce rate
  sybil    — many relays from same /24 subnet (Sybil attack)
  bw_liar  — relay declares abnormally high bandwidth to attract circuits
  flapping — relay keeps disconnecting/reconnecting (high uptime_variance)
  eclipse  — perfectly normal stats but blackholes traffic (high failure rate)
"""

import json
import random
import uuid
from pathlib import Path

# Fixed seed so every run produces the same dataset (reproducible training)
random.seed(42)


def simulate_relay_window(profile: str, relay_id: str | None = None) -> dict:
    """Return one feature vector representing one relay's 1-hour window."""
    rid = relay_id or str(uuid.uuid4())[:8]

    if profile == "normal":
        return {
            "relay_id": rid,
            "profile": profile,
            "announce_rate":        round(random.uniform(0.5, 2.5), 2),
            "uptime_variance":      round(random.uniform(0.0, 0.2),  3),
            "bandwidth_z_score":    round(random.uniform(-1.0, 1.0), 3),
            "subnet_peer_count":    random.randint(1, 5),
            "circuit_failure_rate": round(random.uniform(0.0, 0.1),  3),
        }

    if profile == "sybil":
        return {
            "relay_id": rid,
            "profile": profile,
            "announce_rate":        round(random.uniform(2.0, 5.0),  2),
            "uptime_variance":      round(random.uniform(0.0, 0.3),  3),
            "bandwidth_z_score":    round(random.uniform(-0.5, 0.5), 3),
            "subnet_peer_count":    random.randint(30, 80),            # ← strong signal
            "circuit_failure_rate": round(random.uniform(0.15, 0.35), 3),
        }

    if profile == "bw_liar":
        return {
            "relay_id": rid,
            "profile": profile,
            "announce_rate":        round(random.uniform(3.0, 6.0), 2),
            "uptime_variance":      round(random.uniform(0.0, 0.2),  3),
            "bandwidth_z_score":    round(random.uniform(4.0, 8.0),  3),  # ← strong signal
            "subnet_peer_count":    random.randint(1, 6),
            "circuit_failure_rate": round(random.uniform(0.1, 0.25), 3),
        }

    if profile == "flapping":
        return {
            "relay_id": rid,
            "profile": profile,
            "announce_rate":        round(random.uniform(8.0, 15.0), 2),  # ← strong signal
            "uptime_variance":      round(random.uniform(0.7, 1.0),  3),  # ← strong signal
            "bandwidth_z_score":    round(random.uniform(-1.0, 1.0), 3),
            "subnet_peer_count":    random.randint(1, 5),
            "circuit_failure_rate": round(random.uniform(0.3, 0.6),  3),  # ← strong signal
        }

    if profile == "eclipse":
        # Sneaky: mimics normal BW/uptime perfectly, but blackholes routing
        return {
            "relay_id": rid,
            "profile": profile,
            "announce_rate":        round(random.uniform(0.5, 2.5), 2),    # looks normal
            "uptime_variance":      round(random.uniform(0.0, 0.2),  3),   # looks normal
            "bandwidth_z_score":    round(random.uniform(-1.0, 1.0), 3),   # looks normal
            "subnet_peer_count":    random.randint(1, 5),                  # looks normal
            "circuit_failure_rate": round(random.uniform(0.6, 0.95), 3),  # ← only signal
        }

    raise ValueError(f"Unknown profile: {profile}")


def generate_dataset(
    n_normal: int = 15_000,
    n_anomaly_each: int = 500,
    output_path: str = "data/relay_logs.json",
) -> list[dict]:
    """
    Generate training dataset.
    Returns the sample list so callers don't need to re-read from disk.
    """
    profiles = ["sybil", "bw_liar", "flapping", "eclipse"]
    samples: list[dict] = []

    for _ in range(n_normal):
        samples.append(simulate_relay_window("normal"))

    for p in profiles:
        for _ in range(n_anomaly_each):
            samples.append(simulate_relay_window(p))

    random.shuffle(samples)

    Path(output_path).parent.mkdir(parents=True, exist_ok=True)
    with open(output_path, "w") as f:
        json.dump(samples, f, indent=2)

    total_anomalies = n_anomaly_each * len(profiles)
    print(f"[simulate_logs] Generated {len(samples)} samples → {output_path}")
    print(f"  normal={n_normal}, anomalies={total_anomalies} ({len(profiles)} profiles × {n_anomaly_each})")
    return samples


if __name__ == "__main__":
    generate_dataset()
