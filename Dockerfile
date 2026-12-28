FROM node:22-bookworm-slim AS console
WORKDIR /console
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci --no-fund --no-audit
COPY frontend/ ./
RUN npm run build

FROM python:3.12-slim

# Set working directory
WORKDIR /app

# Install system dependencies
RUN apt-get update && apt-get install -y --no-install-recommends \
    git \
    && rm -rf /var/lib/apt/lists/*

# Copy slim production requirements (excludes chromadb/sentence-transformers to stay under 512MB)
COPY requirements-prod.txt .
RUN pip install --no-cache-dir -r requirements-prod.txt

ENV TIKTOKEN_CACHE_DIR=/app/token-cache
RUN python -c "import tiktoken; tiktoken.get_encoding('cl100k_base')"

# Copy source code
COPY src/ ./src/
COPY scripts/ ./scripts/
COPY benchmarks/ ./benchmarks/
COPY pyproject.toml .
COPY --from=console /console/dist ./frontend/dist

# Create data directory for ChromaDB and SQLite
RUN mkdir -p data/chroma_db

# Expose port
EXPOSE 8000

# Health check
HEALTHCHECK --interval=30s --timeout=10s --start-period=5s --retries=3 \
    CMD python -c "import httpx; httpx.get('http://localhost:8000/health').raise_for_status()" || exit 1

# Run the webhook server
CMD ["python", "-m", "uvicorn", "src.webhook.app:app", "--no-access-log", "--host", "0.0.0.0", "--port", "8000"]
