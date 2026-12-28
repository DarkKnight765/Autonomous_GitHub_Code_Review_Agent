ARG PYTHON_IMAGE=python:3.12-slim@sha256:df5f432ededef71dda688441d1e57f631b2427541ac6cce5cf65da41745d3f76
FROM ${PYTHON_IMAGE}
RUN python -m pip install --disable-pip-version-check --no-cache-dir \
    pytest==8.3.5 pluggy==1.5.0 packaging==24.2 iniconfig==2.1.0 \
    six==1.17.0 typing-extensions==4.13.2 setuptools==75.8.2 \
    python-dateutil==2.9.0.post0 pygments==2.19.2 markdown-it-py==3.0.0 mdurl==0.1.2 \
    attrs==24.3.0 nose==1.3.7 "exceptiongroup==1.2.2;python_version<'3.11'" "tomli==2.2.1;python_version<'3.11'"
ENV PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 HOME=/tmp PYTHONDONTWRITEBYTECODE=1
USER 65534:65534
WORKDIR /tmp
