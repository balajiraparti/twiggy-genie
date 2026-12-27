# Web app: live only, so the bundle carries no menu data.
FROM node:22-slim AS web
WORKDIR /web
COPY web/package.json web/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY web/ ./
RUN npm run build

FROM python:3.11-slim
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 HF_HOME=/home/app/models
RUN useradd --create-home app && install -d -o app /app
WORKDIR /app
COPY backend/requirements.txt backend/requirements.txt
RUN pip install --no-cache-dir -r backend/requirements.txt
# Optional Mem0 memory, off unless MEM0_ENABLED=true. A second step on purpose:
# it needs an older tenacity than requirements.txt pins.
COPY backend/requirements-mem0.txt backend/requirements-mem0.txt
RUN pip install --no-cache-dir -r backend/requirements-mem0.txt
USER app
# Fetch the embedding model now, so a restart never depends on the model host.
RUN python -c "from sentence_transformers import SentenceTransformer; SentenceTransformer('sentence-transformers/all-MiniLM-L6-v2', device='cpu')"
RUN python -c "from faster_whisper import download_model; download_model('base')"
COPY --chown=app . .
RUN python scripts/fetch_dataset.py
COPY --from=web --chown=app /web/dist web/dist
# A hosted copy must opt in to demo accounts. render.yaml does.
ENV HF_HUB_OFFLINE=1 ENABLE_EVAL_TOKENS=false
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=90s CMD ["python", "-c", "import os,urllib.request as u; u.urlopen('http://127.0.0.1:'+os.getenv('PORT','8000')+'/readyz')"]
# One process: background learning and the token limiter live in memory.
CMD ["sh", "-c", "python -m backend.db init && python -m backend.db seed && exec uvicorn backend.main:app --host 0.0.0.0 --port ${PORT:-8000} --proxy-headers --forwarded-allow-ips='*'"]
