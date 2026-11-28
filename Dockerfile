FROM python:3.12-slim-bookworm

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /work
RUN apt-get update \
    && apt-get install -y --no-install-recommends libgomp1 \
    && rm -rf /var/lib/apt/lists/*

COPY requirements.txt .
RUN python -m pip install --no-cache-dir -r requirements.txt
COPY dashboard/ dashboard/
COPY configs/ configs/
COPY src/ src/
COPY scripts/ scripts/
COPY tests/ tests/
ARG GIT_COMMIT=local-unversioned
ENV TBANK_REVISION=${GIT_COMMIT}
LABEL org.opencontainers.image.revision=${GIT_COMMIT}

RUN useradd --create-home --uid 10001 runner \
    && mkdir -p outputs artifacts/runs artifacts/analytics/legacy_v1 \
    && chown -R runner:runner outputs artifacts
USER runner
CMD ["python", "scripts/train_practice.py"]
