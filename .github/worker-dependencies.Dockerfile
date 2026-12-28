# Appended to isolated_worker/regression.Dockerfile only for this project's worker.
# All dependencies come from the trusted main checkout before PR data is fetched.
USER root
COPY requirements-prod.txt /opt/requirements-prod.txt
RUN python -m pip install --disable-pip-version-check --no-cache-dir -r /opt/requirements-prod.txt
ENV TIKTOKEN_CACHE_DIR=/opt/token-cache
RUN python -c "import tiktoken; tiktoken.get_encoding('cl100k_base')"
USER 65534:65534
