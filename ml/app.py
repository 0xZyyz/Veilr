"""
app.py  —  Unified production FastAPI application
ML Anomaly Detection Microservice — Student 2

This single file replaces the previous split between api.py (internal)
and main.py (production). All features from both files are merged here:

Security layer   — API key auth (X-API-Key header), rate limiting (slowapi)
MLOps layer      — APScheduler retrains every 24 h, live-data harvesting
Persistence      — Blacklist survives container restarts (JSON on disk)
Full API surface — /ingest, /score_relay, /batch_score, /blacklist,
                   /scores, /relay/{id}/features, /metrics, /health
Eclipse feedback — /circuit_result lets relay nodes report circuit outcomes,
                   closing the loop for eclipse-attack detection

Run locally (no auth):
  API_SECRET_KEY=dev uvicorn app:app --reload --port 8001

Run in Docker:
  See docker-compose.yml  (gateway on :8080 → this service on :8001)
"""

import asyncio
import csv
import json
import logging
import os
import time
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Optional

from apscheduler.schedulers.background import BackgroundScheduler
from fastapi import FastAPI, HTTPException, Request, Security, status
from fastapi.security import APIKeyHeader
from pydantic import BaseModel, Field
from slowapi import Limiter, _rate_limit_exceeded_handler
from slowapi.errors import RateLimitExceeded
from slowapi.util import get_remote_address

from feature_extractor import extractor
from model import (
    ANOMALY_THRESHOLD,
    FEATURE_COLS,
    load_model,
    score_relay,
    train,
)

# ── Logging ───────────────────────────────────────────────────────────────────
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
log = logging.getLogger("ml_detector")

# ── Paths ─────────────────────────────────────────────────────────────────────
DATA_DIR         = Path("data")
MODELS_DIR       = Path("models")
BLACKLIST_FILE   = DATA_DIR / "blacklist.json"     # persistent blacklist
LIVE_DATA_FILE   = DATA_DIR / "live_normal_data.csv"
TRAINING_DATA    = DATA_DIR / "relay_logs.json"

# ── Security — API key ────────────────────────────────────────────────────────
# REQUIRED: set API_SECRET_KEY env var before running.
# Refusing to fall back to a hardcoded default prevents accidental exposure
# of the key when the repo is pushed to GitHub.
_raw_key = os.getenv("API_SECRET_KEY", "")
if not _raw_key:
    # In development, warn loudly but allow a local-only fallback.
    # In production (IS_PRODUCTION=1), hard-fail at startup.
    if os.getenv("IS_PRODUCTION", "0") == "1":
        raise RuntimeError(
            "API_SECRET_KEY environment variable is not set. "
            "Set it before starting the production server."
        )
    _raw_key = "dev-secret-local-only"
    log.warning("API_SECRET_KEY not set — using insecure dev fallback. "
                "Set IS_PRODUCTION=1 to enforce the env var.")

SECRET_KEY     = _raw_key
api_key_header = APIKeyHeader(name="X-API-Key", auto_error=True)


def require_api_key(key: str = Security(api_key_header)) -> str:
    if key != SECRET_KEY:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Forbidden: invalid or missing X-API-Key header",
        )
    return key


# ── Rate limiter ──────────────────────────────────────────────────────────────
limiter = Limiter(key_func=get_remote_address)

# ── In-memory state ───────────────────────────────────────────────────────────
# blacklist: { relay_id → { score, reason, flagged_at, recovered_at? } }
_blacklist: dict[str, dict] = {}
# full score history for /scores monitoring endpoint
_all_scores: dict[str, dict] = {}
# simple counters for /metrics
_metrics: dict[str, int] = {
    "total_scored":     0,
    "total_anomalies":  0,
    "total_ingested":   0,
    "retrain_count":    0,
}


# ── Blacklist persistence ─────────────────────────────────────────────────────

def _load_blacklist() -> None:
    """Read persisted blacklist from disk into RAM on startup."""
    if BLACKLIST_FILE.exists():
        try:
            with open(BLACKLIST_FILE) as f:
                _blacklist.update(json.load(f))
            log.info(f"[persistence] Loaded {len(_blacklist)} blacklisted relays from disk.")
        except Exception as e:
            log.warning(f"[persistence] Could not load blacklist: {e}")


def _save_blacklist() -> None:
    """Write current in-memory blacklist to disk (called on every change)."""
    DATA_DIR.mkdir(exist_ok=True)
    try:
        with open(BLACKLIST_FILE, "w") as f:
            json.dump(_blacklist, f, indent=2)
    except Exception as e:
        log.warning(f"[persistence] Could not save blacklist: {e}")


# ── MLOps: live data harvesting ───────────────────────────────────────────────

def _harvest_normal_relay(features: dict) -> None:
    """
    Append a confirmed-normal relay's features to the live data CSV.
    This data is merged into the training set during the next retrain cycle.
    relay_id is intentionally excluded — only the ML features are stored.
    """
    DATA_DIR.mkdir(exist_ok=True)
    file_exists = LIVE_DATA_FILE.exists()
    features_only = {k: v for k, v in features.items() if k != "relay_id"}
    try:
        with open(LIVE_DATA_FILE, "a", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=list(features_only.keys()))
            if not file_exists:
                writer.writeheader()
            writer.writerow(features_only)
    except Exception as e:
        log.warning(f"[mlops] Failed to harvest normal relay data: {e}")


# ── MLOps: scheduled retraining ───────────────────────────────────────────────

def _mlops_retrain_job() -> None:
    """
    Scheduled background job: merges live harvested data into the base
    dataset and retrains the ensemble. Runs every 24 hours.

    FIX vs original main.py: the live CSV is now actually merged into
    the training data before retraining, so continuous learning works.
    """
    log.info("[mlops] Starting scheduled retrain cycle...")
    try:
        # Merge live data into base training set if it exists and has rows
        if LIVE_DATA_FILE.exists() and LIVE_DATA_FILE.stat().st_size > 100:
            import pandas as pd
            base_df = pd.read_json(TRAINING_DATA)
            live_df = pd.read_csv(LIVE_DATA_FILE)
            # Assign profile label so train() can filter correctly
            live_df["profile"] = "normal"
            # Assign dummy relay_id so schema matches
            live_df["relay_id"] = "live"
            merged = pd.concat([base_df, live_df], ignore_index=True)
            merged_path = str(DATA_DIR / "relay_logs_merged.json")
            merged.to_json(merged_path, orient="records", indent=2)
            log.info(f"[mlops] Merged {len(live_df)} live samples into training set.")
            train_path = merged_path
        else:
            train_path = str(TRAINING_DATA)

        train(data_path=train_path)
        _metrics["retrain_count"] += 1
        log.info("[mlops] Retrain complete — ensemble hot-swapped in RAM.")

        # Reset live data log to start fresh next cycle
        if LIVE_DATA_FILE.exists():
            LIVE_DATA_FILE.unlink()

    except Exception as e:
        log.error(f"[mlops] Retrain failed: {e}", exc_info=True)


# ── Background: periodic feature rescoring ────────────────────────────────────

async def _periodic_rescore() -> None:
    """
    Every 60 s, re-score all relays with buffered events using the latest
    ensemble brain. Updates blacklist and _all_scores in-place.
    Persists blacklist to disk after each cycle.
    """
    while True:
        await asyncio.sleep(60)
        features_list = extractor.get_all_features()
        changed = False

        for feats in features_list:
            rid    = feats["relay_id"]
            result = score_relay(feats)
            _all_scores[rid] = {**feats, **result, "updated_at": time.time()}

            if result["is_anomaly"] and rid not in _blacklist:
                _blacklist[rid] = {
                    "score":      result["score"],
                    "reason":     result["reason"],
                    "flagged_at": time.time(),
                }
                log.info(f"[rescore] Flagged {rid}: {result['reason']}")
                changed = True

            elif not result["is_anomaly"] and rid in _blacklist:
                _blacklist[rid]["recovered_at"] = time.time()
                del _blacklist[rid]
                log.info(f"[rescore] Relay {rid} recovered — removed from blacklist.")
                changed = True

        stale = extractor.cleanup_stale_relays()
        for rid in stale:
            if rid in _blacklist:
                del _blacklist[rid]
                changed = True
            _all_scores.pop(rid, None)

        if changed:
            _save_blacklist()


# ── App lifespan ──────────────────────────────────────────────────────────────

@asynccontextmanager
async def lifespan(app: FastAPI):
    # 1. Load persisted blacklist from disk
    _load_blacklist()

    # 2. Auto-train if models are missing (zero-downtime bootstrap)
    if not Path("models/isolation_forest.pkl").exists():
        log.info("[startup] No trained model found — auto-training now...")
        if not TRAINING_DATA.exists():
            log.info("[startup] No training data — generating synthetic dataset...")
            from data.simulate_logs import generate_dataset
            generate_dataset(output_path=str(TRAINING_DATA))
        train(data_path=str(TRAINING_DATA))
        log.info("[startup] Auto-training complete.")

    # 3. Warm the RAM cache (avoids cold-start latency on first request)
    load_model()
    log.info("[startup] Ensemble brain loaded into RAM cache.")

    # 4. Start MLOps scheduler (24 h retrain cycle)
    scheduler = BackgroundScheduler()
    scheduler.add_job(_mlops_retrain_job, "interval", hours=24)
    scheduler.start()
    log.info("[startup] MLOps scheduler started (24 h retrain interval).")

    # 5. Start async feature rescoring loop
    rescore_task = asyncio.create_task(_periodic_rescore())
    log.info("[startup] Periodic rescore task started (60 s interval).")

    yield  # server runs here

    # Shutdown
    rescore_task.cancel()
    scheduler.shutdown(wait=False)
    _save_blacklist()
    log.info("[shutdown] Blacklist persisted. Goodbye.")


# ── FastAPI app ───────────────────────────────────────────────────────────────

app = FastAPI(
    title="ML Anomaly Detector — Privacy Routing Network",
    description=(
        "Ensemble (IF + LOF) relay scoring microservice. "
        "Detects Sybil, BW-liar, flapping, and Eclipse attacks."
    ),
    version="3.0.0",
    lifespan=lifespan,
)
app.state.limiter = limiter
app.add_exception_handler(RateLimitExceeded, _rate_limit_exceeded_handler)


# ── Pydantic schemas ──────────────────────────────────────────────────────────

class IngestEvent(BaseModel):
    relay_id:        str
    timestamp:       float = Field(default_factory=time.time)
    ip:              str
    subnet:          str
    bandwidth_mbps:  float
    circuit_success: Optional[bool] = True


class CircuitResult(BaseModel):
    """
    Posted by Student 4 relay nodes after a circuit attempt completes.
    This closes the eclipse-detection feedback loop that was missing in
    the original code.
    """
    relay_id:       str
    circuit_success: bool
    timestamp:      float = Field(default_factory=time.time)


class RelayFeatures(BaseModel):
    relay_id:             str
    announce_rate:        float
    uptime_variance:      float
    bandwidth_z_score:    float
    subnet_peer_count:    int
    circuit_failure_rate: float


class ScoreResponse(BaseModel):
    relay_id:   str
    is_anomaly: bool
    # score and reason are included for internal/team use.
    # Nginx strips them before responses reach the public internet
    # via the proxy_hide_header directives in nginx.conf.
    score:      float
    reason:     Optional[str]
    threshold:  float = ANOMALY_THRESHOLD


# ── Endpoints ─────────────────────────────────────────────────────────────────

@app.get("/health")
@limiter.limit("30/minute")
def health(request: Request):
    """Liveness probe — no auth required (used by Docker healthcheck)."""
    return {
        "status":             "ok",
        "version":            "3.0.0",
        "blacklisted_relays": len(_blacklist),
        "scored_relays":      len(_all_scores),
    }


@app.get("/metrics")
@limiter.limit("30/minute")
def metrics(request: Request, api_key: str = Security(require_api_key)):
    """
    Prometheus-style counters for monitoring dashboards and soutenance demo.
    Shows totals since last container restart.
    """
    return {
        **_metrics,
        "blacklist_size":  len(_blacklist),
        "tracked_relays":  len(_all_scores),
        "anomaly_rate":    (
            round(_metrics["total_anomalies"] / _metrics["total_scored"], 4)
            if _metrics["total_scored"] > 0 else 0.0
        ),
    }


@app.post("/ingest")
@limiter.limit("200/minute")
def ingest(event: IngestEvent, request: Request,
           api_key: str = Security(require_api_key)):
    """
    Receive a raw DHT announcement event from Student 1.
    Buffers the event for sliding-window feature extraction.
    Does not score immediately — scoring is batched every 60 s.
    """
    extractor.ingest_event(
        relay_id=event.relay_id,
        event={
            "timestamp":       event.timestamp,
            "bandwidth_mbps":  event.bandwidth_mbps,
            "subnet":          event.subnet,
            "circuit_success": event.circuit_success,
        },
    )
    _metrics["total_ingested"] += 1
    return {"status": "buffered", "relay_id": event.relay_id}


@app.post("/circuit_result")
@limiter.limit("200/minute")
def circuit_result(result: CircuitResult, request: Request,
                   api_key: str = Security(require_api_key)):
    """
    Receive circuit outcome feedback from Student 4 relay nodes.

    FIX: This endpoint was completely absent in the original code,
    meaning circuit_failure_rate — the only signal for Eclipse attack
    detection — was never updated from real relay outcomes.
    Now Student 4 posts here after every circuit attempt, and the
    feature extractor updates the relay's success/failure record.
    """
    extractor.ingest_event(
        relay_id=result.relay_id,
        event={
            "timestamp":       result.timestamp,
            "bandwidth_mbps":  0.0,   # no BW data in circuit results
            "subnet":          "0.0.0",  # placeholder — subnet already known
            "circuit_success": result.circuit_success,
        },
    )
    return {"status": "recorded", "relay_id": result.relay_id}


@app.post("/score_relay", response_model=ScoreResponse)
@limiter.limit("60/minute")
def score_relay_endpoint(features: RelayFeatures, request: Request,
                          api_key: str = Security(require_api_key)):
    """
    Score a relay given explicit feature values.
    Updates blacklist immediately and harvests normal data for MLOps.
    """
    feats_dict = features.model_dump()
    rid = feats_dict.pop("relay_id")

    result = score_relay(feats_dict)
    _metrics["total_scored"] += 1

    _all_scores[rid] = {**feats_dict, **result, "updated_at": time.time()}

    if result["is_anomaly"]:
        _metrics["total_anomalies"] += 1
        _blacklist[rid] = {
            "score":      result["score"],
            "reason":     result["reason"],
            "flagged_at": time.time(),
        }
        _save_blacklist()
        log.info(f"[score] Blocked {rid}: {result['reason']}")
    else:
        # Harvest confirmed-normal features for the next retrain cycle
        _harvest_normal_relay(feats_dict)
        # If relay previously flagged and now recovered, remove it
        if rid in _blacklist:
            del _blacklist[rid]
            _save_blacklist()

    return ScoreResponse(
        relay_id=rid,
        is_anomaly=result["is_anomaly"],
        score=result["score"],
        reason=result["reason"],
    )


@app.post("/batch_score")
@limiter.limit("10/minute")
def batch_score(relays: list[RelayFeatures], request: Request,
                api_key: str = Security(require_api_key)):
    """Score multiple relays in one call — for sprint integration tests."""
    return [score_relay_endpoint(r, request, api_key) for r in relays]


@app.get("/blacklist")
@limiter.limit("120/minute")
def get_blacklist(request: Request, api_key: str = Security(require_api_key)):
    """
    Current blacklisted relay feed.
    Polled every 30 s by Student 1 (DHT) and Student 5 (client).
    """
    return {
        "blacklisted":  list(_blacklist.keys()),
        "details":      _blacklist,
        "count":        len(_blacklist),
        "generated_at": time.time(),
    }


@app.get("/scores")
@limiter.limit("30/minute")
def get_all_scores(request: Request, api_key: str = Security(require_api_key)):
    """Full scoring state for all tracked relays — monitoring and debugging."""
    return {
        "relays":    list(_all_scores.values()),
        "total":     len(_all_scores),
        "anomalies": sum(1 for v in _all_scores.values() if v.get("is_anomaly")),
    }


@app.get("/relay/{relay_id}/features")
@limiter.limit("60/minute")
def get_relay_features(relay_id: str, request: Request,
                        api_key: str = Security(require_api_key)):
    """Return current computed features for a relay from its buffered events."""
    feats = extractor.get_features(relay_id)
    if feats is None:
        raise HTTPException(
            status_code=404,
            detail=f"Relay '{relay_id}' not found or has insufficient events (need ≥ 3).",
        )
    return feats
