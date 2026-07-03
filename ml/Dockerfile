# Dockerfile
# Multi-stage is overkill for an academic project; single stage is cleaner.
# Using python:3.12-slim — same base as the team stubs.

FROM python:3.12-slim

WORKDIR /app

# Install dependencies first (cached layer — only rebuilds on requirements change)
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# Copy source code
COPY . .

# Pre-train the model at build time so the container starts instantly.
# If relay_logs.json is already present (e.g. mounted volume), it uses that.
# Otherwise generate_dataset() creates it from scratch.
RUN python -c "\
from pathlib import Path; \
from data.simulate_logs import generate_dataset; \
from model import train; \
Path('data').mkdir(exist_ok=True); \
generate_dataset(output_path='data/relay_logs.json') \
    if not Path('data/relay_logs.json').exists() else None; \
train(data_path='data/relay_logs.json'); \
print('Model pre-trained successfully.') \
"

EXPOSE 8001

# FIX vs original: entrypoint is now app.py (unified), not api.py or main.py.
# Gunicorn manages worker processes; uvicorn workers handle async correctly.
# Workers=1 for a single-process deployment — increase if you add Redis-backed
# rate limiting (otherwise each worker has its own counter).
CMD ["gunicorn", "app:app", \
     "--worker-class", "uvicorn.workers.UvicornWorker", \
     "--workers", "1", \
     "--bind", "0.0.0.0:8001", \
     "--timeout", "120", \
     "--access-logfile", "-"]
