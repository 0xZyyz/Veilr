FROM python:3.11-slim

WORKDIR /app
COPY ml/requirements.txt ml/
RUN pip install --no-cache-dir -r ml/requirements.txt

COPY ml/ ml/
