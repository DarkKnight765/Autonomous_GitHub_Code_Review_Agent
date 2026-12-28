FROM node:22-bookworm-slim AS console
WORKDIR /console
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci --no-fund --no-audit
COPY frontend/ ./
RUN npm run build

FROM python:3.12-slim
WORKDIR /app
COPY requirements-prod.txt .
RUN python -m pip install --no-cache-dir -r requirements-prod.txt

ENV TIKTOKEN_CACHE_DIR=/app/token-cache
RUN python -c "import tiktoken; tiktoken.get_encoding('cl100k_base')"

# The API reads GitHub through its client. Git and the test runner live in Actions.
COPY src/ ./src/
COPY scripts/ ./scripts/
COPY --from=console /console/dist ./frontend/dist
RUN mkdir -p data

EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=10s --start-period=5s --retries=3 \
    CMD python -c "import httpx; httpx.get('http://localhost:8000/health').raise_for_status()" || exit 1

CMD ["python", "-m", "uvicorn", "src.webhook.app:app", "--no-access-log", "--host", "0.0.0.0", "--port", "8000"]
