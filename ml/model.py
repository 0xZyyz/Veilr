"""
model.py
Ensemble anomaly detection brain: Isolation Forest + Local Outlier Factor.

Both models must independently flag a relay as anomalous for it to be
blocked. This AND-voting strategy reduces false positives significantly
compared to a single model.

Key design decisions:
  - Trained on NORMAL data only → learns the healthy distribution
  - StandardScaler applied before both models (equal feature weight)
  - RAM cache (_cached_brain) avoids disk reads on every API request
  - ANOMALY_THRESHOLD exported for api.py compatibility (IF score only,
    used for monitoring/metrics — the actual block decision uses predict())
"""

import json
import pickle
from pathlib import Path

import numpy as np
import pandas as pd
from sklearn.ensemble import IsolationForest
from sklearn.neighbors import LocalOutlierFactor
from sklearn.metrics import classification_report, confusion_matrix
from sklearn.preprocessing import StandardScaler

# ── Constants ─────────────────────────────────────────────────────────────────
FEATURE_COLS = [
    "announce_rate",
    "uptime_variance",
    "bandwidth_z_score",
    "subnet_peer_count",
    "circuit_failure_rate",
]

MODEL_IF_PATH  = "models/isolation_forest.pkl"
MODEL_LOF_PATH = "models/local_outlier_factor.pkl"
SCALER_PATH    = "models/scaler.pkl"

# Exported so api.py / tests can import it without crashing.
# This is the IF decision_function threshold used for the /scores monitoring
# endpoint only. The actual block/pass decision is made by ensemble predict().
ANOMALY_THRESHOLD: float = 0.008

# ── RAM cache — avoids pickle.load on every request ───────────────────────────
_cached_brain: tuple | None = None


# ── Data loading ──────────────────────────────────────────────────────────────

def load_data(path: str = "data/relay_logs.json") -> pd.DataFrame:
    with open(path) as f:
        raw = json.load(f)
    df = pd.DataFrame(raw)
    print(f"[model] Loaded {len(df)} samples — "
          f"profiles: {df['profile'].value_counts().to_dict()}")
    return df


# ── Training ──────────────────────────────────────────────────────────────────

def train(data_path: str = "data/simulate_logs.json") -> tuple:
    """
    Train the Isolation Forest + LOF ensemble on normal-only data.
    Saves all three artefacts to disk and clears the RAM cache so the
    next API request hot-swaps to the fresh model.

    Returns (model_if, model_lof, scaler) — same shape as load_model().
    """
    global _cached_brain

    df = load_data(data_path)
    X_train = df[df["profile"] == "normal"][FEATURE_COLS].values

    scaler = StandardScaler()
    X_scaled = scaler.fit_transform(X_train)

    # Isolation Forest
    model_if = IsolationForest(
        n_estimators=300,
        max_samples="auto",
        contamination=0.05,
        max_features=1.0,
        bootstrap=False,
        random_state=42,
        n_jobs=-1,
    )
    model_if.fit(X_scaled)

    # Local Outlier Factor (novelty=True → exposes predict() for new data)
    model_lof = LocalOutlierFactor(
        n_neighbors=20,
        novelty=True,
        contamination=0.05,
    )
    model_lof.fit(X_scaled)

    Path("models").mkdir(exist_ok=True)
    with open(MODEL_IF_PATH, "wb")  as f: pickle.dump(model_if,  f)
    with open(MODEL_LOF_PATH, "wb") as f: pickle.dump(model_lof, f)
    with open(SCALER_PATH, "wb")    as f: pickle.dump(scaler,    f)

    # Invalidate cache so next load_model() reads fresh artefacts
    _cached_brain = None

    print(f"[model] Ensemble trained on {len(X_train)} normal samples.")
    print(f"[model] Artefacts saved → models/")

    return model_if, model_lof, scaler


# ── Loading ───────────────────────────────────────────────────────────────────

def load_model() -> tuple:
    """
    Load the ensemble brain from disk into RAM cache.
    Returns (model_if, model_lof, scaler).
    Raises FileNotFoundError if artefacts are missing (train first).
    """
    global _cached_brain
    if _cached_brain is not None:
        return _cached_brain

    if not Path(MODEL_IF_PATH).exists():
        raise FileNotFoundError(
            f"Model not found at {MODEL_IF_PATH}. "
            "Run `python model.py` or let the app auto-train on startup."
        )

    with open(MODEL_IF_PATH,  "rb") as f: model_if  = pickle.load(f)
    with open(MODEL_LOF_PATH, "rb") as f: model_lof = pickle.load(f)
    with open(SCALER_PATH,    "rb") as f: scaler    = pickle.load(f)

    _cached_brain = (model_if, model_lof, scaler)
    return _cached_brain


# ── Scoring ───────────────────────────────────────────────────────────────────

def score_relay(features: dict) -> dict:
    """
    Score one relay using the ensemble.

    Voting rule: BOTH models must predict -1 (anomaly) to set is_anomaly=True.
    One model flagging alone is not enough — reduces false positives.

    Returns:
      score      — IF decision_function value (float, for monitoring)
      is_anomaly — bool (the actual block/pass decision)
      reason     — human-readable explanation, or None
    """
    model_if, model_lof, scaler = load_model()

    vec        = np.array([[features[col] for col in FEATURE_COLS]])
    vec_scaled = scaler.transform(vec)

    if_vote  = int(model_if.predict(vec_scaled)[0])   # 1 = normal, -1 = anomaly
    lof_vote = int(model_lof.predict(vec_scaled)[0])  # same convention

    # AND-vote: both must agree — reduces false positives
    # Hard rule: circuit_failure_rate ≥ 0.5 is always anomalous (eclipse/blackhole)
    # because a relay dropping half its circuits is objectively broken/malicious,
    # regardless of whether the ensemble catches it.
    is_anomaly = ((if_vote == -1) and (lof_vote == -1)) or \
                 (features["circuit_failure_rate"] >= 0.5)

    # IF score for monitoring (not used for the block decision)
    if_score = float(model_if.decision_function(vec_scaled)[0])

    return {
        "score":      round(if_score, 4),
        "is_anomaly": bool(is_anomaly),
        "reason":     _explain(features) if is_anomaly else None,
    }


def _explain(features: dict) -> str:
    """
    Rule-based post-hoc explanation of which features triggered the flag.
    Runs only after the ensemble has already decided is_anomaly=True.
    """
    reasons: list[str] = []

    if features["announce_rate"] > 4.0:
        reasons.append(
            f"announce_rate={features['announce_rate']} (threshold >4.0)"
        )
    if features["subnet_peer_count"] > 15:
        reasons.append(
            f"subnet_peer_count={features['subnet_peer_count']} "
            f"(possible Sybil, threshold >15)"
        )
    if features["bandwidth_z_score"] > 2.5:
        reasons.append(
            f"bandwidth_z_score={features['bandwidth_z_score']} "
            f"(BW inflation, threshold >2.5)"
        )
    if features["uptime_variance"] > 0.5:
        reasons.append(
            f"uptime_variance={features['uptime_variance']} "
            f"(flapping, threshold >0.5)"
        )
    if features["circuit_failure_rate"] > 0.4:
        reasons.append(
            f"circuit_failure_rate={features['circuit_failure_rate']} "
            f"(routing blackhole / Eclipse, threshold >0.4)"
        )
    elif features["circuit_failure_rate"] > 0.25:
        reasons.append(
            f"circuit_failure_rate={features['circuit_failure_rate']} "
            f"(degraded relay, threshold >0.25)"
        )

    return ("; ".join(reasons)
            if reasons
            else "subtle combination of abnormal features detected by ensemble")


# ── Evaluation ────────────────────────────────────────────────────────────────

def evaluate(data_path: str = "data/relay_logs.json") -> None:
    model_if, model_lof, scaler = load_model()
    df = load_data(data_path)

    X      = scaler.transform(df[FEATURE_COLS].values)
    if_a   = (model_if.predict(X)  == -1).astype(int)
    lof_a  = (model_lof.predict(X) == -1).astype(int)
    preds  = if_a & lof_a                              # AND-vote
    y_true = (df["profile"] != "normal").astype(int).values

    print("\n── Ensemble Evaluation ──────────────────────────────")
    print("Voting: both IF and LOF must agree to flag.\n")
    cm = confusion_matrix(y_true, preds)
    print("Confusion matrix (rows=actual, cols=predicted):")
    print(f"             Normal  Anomaly")
    for i, lbl in enumerate(["Normal ", "Anomaly"]):
        print(f"  {lbl}  {cm[i]}")
    print()
    print(classification_report(y_true, preds,
                                 target_names=["normal", "anomaly"]))

    df["score"] = model_if.decision_function(X)
    print("Mean IF score per profile:")
    print(df.groupby("profile")["score"].mean().sort_values())


# ── Entrypoint ────────────────────────────────────────────────────────────────

if __name__ == "__main__":
    data_file = "data/relay_logs.json"
    if not Path(data_file).exists():
        from simulate_logs import generate_dataset
        generate_dataset(output_path=data_file)
    train(data_path=data_file)
    evaluate(data_path=data_file)
