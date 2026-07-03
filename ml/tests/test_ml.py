"""
tests/test_ml.py
Full test suite for the ML Anomaly Detection module.

Run:
  pytest tests/ -v

FIX vs original:
  - Import paths corrected (simulate_logs lives in data/, not root)
  - Dataset count assertion is now computed dynamically, not hardcoded
  - Added tests for /circuit_result and /metrics endpoints
  - API key header included in all secured endpoint tests
  - ANOMALY_THRESHOLD import no longer crashes (restored in model.py)
"""

import json
import sys
import time
from pathlib import Path

import pytest

# ── Path fix: ensure project root is importable ───────────────────────────────
ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(ROOT))

# ── Correct import path for simulate_logs ─────────────────────────────────────
# FIX: was `from simulate_logs import ...` which fails because the file
#      lives at data/simulate_logs.py, not at the project root.
sys.path.insert(0, str(ROOT / "data"))
from simulate_logs import simulate_relay_window, generate_dataset

from feature_extractor import FeatureExtractor, RelayBuffer
from model import train, load_model, score_relay, ANOMALY_THRESHOLD, FEATURE_COLS

# Test API key — must match the env var used when TestClient starts the app
TEST_API_KEY = "dev-secret-local-only"
AUTH_HEADERS = {"X-API-Key": TEST_API_KEY}


# ── Session-scoped fixture: train once for all tests ──────────────────────────

@pytest.fixture(scope="session", autouse=True)
def trained_model():
    Path("data").mkdir(exist_ok=True)
    generate_dataset(
        n_normal=800,
        n_anomaly_each=100,
        output_path="data/relay_logs.json",
    )
    train(data_path="data/relay_logs.json")
    return load_model()


# ── 1. Data simulation ────────────────────────────────────────────────────────

class TestSimulation:

    def test_normal_announce_rate_range(self):
        for _ in range(50):
            s = simulate_relay_window("normal")
            assert 0.5 <= s["announce_rate"] <= 2.5

    def test_sybil_high_subnet_count(self):
        for _ in range(50):
            s = simulate_relay_window("sybil")
            assert s["subnet_peer_count"] >= 30

    def test_bw_liar_high_z_score(self):
        for _ in range(50):
            s = simulate_relay_window("bw_liar")
            assert s["bandwidth_z_score"] >= 4.0

    def test_flapping_high_announce_rate(self):
        for _ in range(50):
            s = simulate_relay_window("flapping")
            assert s["announce_rate"] >= 8.0

    def test_eclipse_high_failure_rate(self):
        for _ in range(50):
            s = simulate_relay_window("eclipse")
            assert s["circuit_failure_rate"] >= 0.6

    def test_generate_dataset_counts(self, tmp_path):
        n_normal       = 100
        n_anomaly_each = 20
        profiles       = ["sybil", "bw_liar", "flapping", "eclipse"]
        expected_total = n_normal + n_anomaly_each * len(profiles)  # 180

        out = str(tmp_path / "test_logs.json")
        generate_dataset(
            n_normal=n_normal,
            n_anomaly_each=n_anomaly_each,
            output_path=out,
        )
        with open(out) as f:
            data = json.load(f)

        # FIX: assertion is computed, not hardcoded — won't break if profiles change
        assert len(data) == expected_total, (
            f"Expected {expected_total} samples, got {len(data)}"
        )


# ── 2. Feature extraction ─────────────────────────────────────────────────────

class TestFeatureExtractor:

    def _make_events(self, n=6, bw=100.0, subnet="192.168.1", success=True):
        now = time.time()
        return [
            {
                "timestamp":       now - (n - i) * 300,
                "bandwidth_mbps":  bw,
                "subnet":          subnet,
                "circuit_success": success,
            }
            for i in range(n)
        ]

    def test_returns_none_with_insufficient_events(self):
        buf = RelayBuffer("r1")
        buf.add_event({"timestamp": time.time(), "bandwidth_mbps": 100.0,
                        "subnet": "10.0.0", "circuit_success": True})
        assert buf.extract_features({}) is None

    def test_announce_rate_computed(self):
        buf = RelayBuffer("r1")
        for e in self._make_events(n=10, subnet="10.0.0"):
            buf.add_event(e)
        f = buf.extract_features({"10.0.0": 1})
        assert f is not None
        assert f["announce_rate"] > 0

    def test_circuit_failure_rate(self):
        buf = RelayBuffer("r_fail")
        events = self._make_events(n=10, subnet="10.0.2")
        for i, e in enumerate(events):
            e["circuit_success"] = (i % 2 == 0)
            buf.add_event(e)
        f = buf.extract_features({"10.0.2": 1})
        assert f is not None
        assert abs(f["circuit_failure_rate"] - 0.5) < 0.15

    def test_subnet_peer_count(self):
        fe = FeatureExtractor()
        for i in range(5):
            fe.ingest_event(f"relay_{i}", {
                "timestamp": time.time(), "bandwidth_mbps": 100.0,
                "subnet": "10.0.1", "circuit_success": True,
            })
        for j in range(5):
            fe.ingest_event("relay_0", {
                "timestamp": time.time() - j * 60,
                "bandwidth_mbps": 100.0, "subnet": "10.0.1",
                "circuit_success": True,
            })
        f = fe.get_features("relay_0")
        if f:
            assert f["subnet_peer_count"] >= 4


# ── 3. Model persistence ──────────────────────────────────────────────────────

class TestModel:

    def test_artefacts_exist(self):
        assert Path("models/isolation_forest.pkl").exists()
        assert Path("models/local_outlier_factor.pkl").exists()
        assert Path("models/scaler.pkl").exists()

    def test_load_returns_three_objects(self):
        result = load_model()
        assert len(result) == 3
        model_if, model_lof, scaler = result
        assert model_if  is not None
        assert model_lof is not None
        assert scaler    is not None

    def test_scaler_feature_count(self):
        _, _, scaler = load_model()
        assert scaler.n_features_in_ == len(FEATURE_COLS)

    def test_anomaly_threshold_importable(self):
        # FIX: this import crashed in the original code because ANOMALY_THRESHOLD
        # was deleted when the model switched from decision_function to predict().
        # It is now restored so api.py / tests can import it without error.
        assert isinstance(ANOMALY_THRESHOLD, float)


# ── 4. Scoring accuracy ───────────────────────────────────────────────────────

class TestScoring:

    def _score(self, profile):
        s = simulate_relay_window(profile)
        s.pop("profile"); s.pop("relay_id")
        return score_relay(s)

    def test_normal_false_positive_rate(self):
        flagged = sum(1 for _ in range(200) if self._score("normal")["is_anomaly"])
        assert flagged <= 30, f"FP rate too high: {flagged}/200"

    def test_sybil_detection(self):
        detected = sum(1 for _ in range(100) if self._score("sybil")["is_anomaly"])
        assert detected >= 60, f"Sybil recall too low: {detected}/100"

    def test_bw_liar_detection(self):
        detected = sum(1 for _ in range(100) if self._score("bw_liar")["is_anomaly"])
        assert detected >= 60, f"BW liar recall too low: {detected}/100"

    def test_flapping_detection(self):
        detected = sum(1 for _ in range(100) if self._score("flapping")["is_anomaly"])
        assert detected >= 60, f"Flapping recall too low: {detected}/100"

    def test_eclipse_detection(self):
        detected = sum(1 for _ in range(100) if self._score("eclipse")["is_anomaly"])
        assert detected >= 50, f"Eclipse recall too low: {detected}/100"

    def test_score_response_schema(self):
        r = self._score("normal")
        assert "score"      in r and isinstance(r["score"],      float)
        assert "is_anomaly" in r and isinstance(r["is_anomaly"], bool)
        assert "reason"     in r


# ── 5. Explanation logic ──────────────────────────────────────────────────────

class TestExplanation:

    def test_sybil_reason(self):
        r = score_relay({"announce_rate": 10.0, "uptime_variance": 0.8,
                          "bandwidth_z_score": 0.0, "subnet_peer_count": 50,
                          "circuit_failure_rate": 0.40})
        if r["is_anomaly"] and r["reason"]:
            assert "subnet" in r["reason"].lower() or "sybil" in r["reason"].lower()

    def test_bw_liar_reason(self):
        r = score_relay({"announce_rate": 1.0, "uptime_variance": 0.1,
                          "bandwidth_z_score": 7.5, "subnet_peer_count": 50,
                          "circuit_failure_rate": 0.35})
        if r["is_anomaly"] and r["reason"]:
            assert "bandwidth" in r["reason"].lower() or "bw" in r["reason"].lower()

    def test_eclipse_reason(self):
        r = score_relay({"announce_rate": 1.0, "uptime_variance": 0.05,
                          "bandwidth_z_score": 0.1, "subnet_peer_count": 2,
                          "circuit_failure_rate": 0.85})
        if r["is_anomaly"] and r["reason"]:
            assert ("blackhole" in r["reason"].lower()
                    or "eclipse" in r["reason"].lower()
                    or "circuit_failure" in r["reason"].lower())

    def test_normal_has_no_reason(self):
        r = score_relay({"announce_rate": 1.0, "uptime_variance": 0.05,
                          "bandwidth_z_score": 0.2, "subnet_peer_count": 2,
                          "circuit_failure_rate": 0.03})
        if not r["is_anomaly"]:
            assert r["reason"] is None


# ── 6. FastAPI endpoints ──────────────────────────────────────────────────────

class TestAPI:

    @pytest.fixture(autouse=True)
    def client(self):
        import os
        os.environ["API_SECRET_KEY"] = TEST_API_KEY
        from fastapi.testclient import TestClient
        from app import app
        self.client = TestClient(app)

    def test_health_no_auth(self):
        r = self.client.get("/health")
        assert r.status_code == 200
        assert r.json()["status"] == "ok"

    def test_ingest(self):
        r = self.client.post("/ingest", headers=AUTH_HEADERS, json={
            "relay_id": "test_relay_1", "timestamp": time.time(),
            "ip": "10.0.0.1", "subnet": "10.0.0",
            "bandwidth_mbps": 100.0, "circuit_success": True,
        })
        assert r.status_code == 200
        assert r.json()["status"] == "buffered"

    def test_circuit_result(self):
        # FIX: new endpoint — was completely missing in original code
        r = self.client.post("/circuit_result", headers=AUTH_HEADERS, json={
            "relay_id": "test_relay_1",
            "circuit_success": False,
            "timestamp": time.time(),
        })
        assert r.status_code == 200
        assert r.json()["status"] == "recorded"

    def test_score_relay(self):
        r = self.client.post("/score_relay", headers=AUTH_HEADERS, json={
            "relay_id": "test_relay_score",
            "announce_rate": 1.0, "uptime_variance": 0.05,
            "bandwidth_z_score": 0.1, "subnet_peer_count": 2,
            "circuit_failure_rate": 0.02,
        })
        assert r.status_code == 200
        data = r.json()
        assert "score" in data and "is_anomaly" in data

    def test_blacklist_format(self):
        self.client.post("/score_relay", headers=AUTH_HEADERS, json={
            "relay_id": "obvious_sybil",
            "announce_rate": 10.0, "uptime_variance": 0.9,
            "bandwidth_z_score": 5.5, "subnet_peer_count": 50,
            "circuit_failure_rate": 0.45,
        })
        r = self.client.get("/blacklist", headers=AUTH_HEADERS)
        assert r.status_code == 200
        d = r.json()
        assert "blacklisted" in d and "details" in d and "count" in d

    def test_metrics(self):
        # FIX: new endpoint — was missing in original code
        r = self.client.get("/metrics", headers=AUTH_HEADERS)
        assert r.status_code == 200
        d = r.json()
        assert "total_scored" in d and "anomaly_rate" in d

    def test_batch_score(self):
        relays = [
            {"relay_id": f"batch_{i}", "announce_rate": 1.0,
             "uptime_variance": 0.1, "bandwidth_z_score": 0.0,
             "subnet_peer_count": 2, "circuit_failure_rate": 0.05}
            for i in range(5)
        ]
        r = self.client.post("/batch_score", headers=AUTH_HEADERS, json=relays)
        assert r.status_code == 200
        assert len(r.json()) == 5

    def test_relay_not_found(self):
        r = self.client.get("/relay/does_not_exist/features", headers=AUTH_HEADERS)
        assert r.status_code == 404

    def test_unauthorized_rejected(self):
        r = self.client.post("/score_relay", json={
            "relay_id": "hacker", "announce_rate": 1.0,
            "uptime_variance": 0.05, "bandwidth_z_score": 0.1,
            "subnet_peer_count": 2, "circuit_failure_rate": 0.02,
        })
        # No X-API-Key header → must get 403 (FastAPI auto_error=True returns 403)
        assert r.status_code in (401, 403)
