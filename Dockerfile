# syntax=docker/dockerfile:1

FROM python:3.12-slim AS builder

ENV PYTHONDONTWRITEBYTECODE=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /build

COPY pyproject.toml README.md CHANGELOG.md CONTRIBUTING.md MANIFEST.in ./
COPY cgt.py income.py cash.py divvy_review.py divvy_actions.py cgt_export.py ./
COPY divvy_ui ./divvy_ui

RUN python -m pip wheel --no-cache-dir --wheel-dir /wheels .


FROM python:3.12-slim AS runtime

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    DIVVY_HOST=0.0.0.0 \
    DIVVY_PORT=8765 \
    DIVVY_ALLOW_NON_LOCAL=1 \
    DIVVY_DATA_DIR=/data

WORKDIR /app

COPY --from=builder /wheels /wheels
RUN python -m pip install --no-cache-dir --no-index --find-links /wheels divvyau \
    && rm -rf /wheels

COPY samples/demo-trades.synthetic.csv /app/samples/demo-trades.synthetic.csv

RUN groupadd --gid 10001 divvy \
    && useradd --uid 10001 --gid 10001 --home-dir /data --no-create-home --shell /usr/sbin/nologin divvy \
    && mkdir -p /data \
    && chown 10001:10001 /data \
    && chmod 0750 /data

USER 10001:10001

EXPOSE 8765

HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
    CMD ["python", "-m", "divvy_ui.healthcheck"]

CMD ["python", "-m", "divvy_ui"]
