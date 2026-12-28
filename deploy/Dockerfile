FROM ghcr.io/astral-sh/uv:0.14.0@sha256:63f073253f2826c7776cfd6072c08003422c4ada0ed87c7edc734ad2358f2c7f AS uv
FROM python:3.14.6-slim@sha256:7bec7ddcddeff7975d6ba9b4be7dd6f6b2f55e7491539145e2978f7f97ce9144 AS python
WORKDIR /app
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1
RUN mkdir /models /accounts && chown 10001:10001 /models /accounts
FROM python AS deps
COPY --from=uv /uv /usr/local/bin/uv
ENV UV_PYTHON_DOWNLOADS=never UV_LINK_MODE=copy UV_HTTP_TIMEOUT=90
COPY pyproject.toml uv.lock ./
FROM deps AS backend_deps
RUN --mount=type=cache,target=/root/.cache/uv uv sync --locked --no-dev --no-install-project
FROM deps AS inference_deps
RUN --mount=type=cache,target=/root/.cache/uv uv sync --locked --only-group inference --no-install-project
FROM deps AS training_deps
RUN --mount=type=cache,target=/root/.cache/uv uv sync --locked --only-group training --no-install-project
FROM python AS model_base
COPY --chmod=u=rwX,go=rX procurement/__init__.py procurement/runtime.py procurement/
COPY --chmod=u=rwX,go=rX procurement/domain/ procurement/domain/
COPY --chmod=u=rwX,go=rX procurement/ml/__init__.py procurement/ml/ranker.py procurement/ml/
COPY --chmod=u=rwX,go=rX scripts/__init__.py scripts/start.py scripts/
ENTRYPOINT ["/app/.venv/bin/python","-m","scripts.start"]
FROM model_base AS training
COPY --from=training_deps /app/.venv .venv/
COPY --chmod=u=rwX,go=rX procurement/ml/train.py procurement/ml/corpus.py procurement/ml/assessment.py procurement/ml/
COPY --chmod=u=rwX,go=rX procurement/service/__init__.py procurement/service/matching.py procurement/service/
USER 10001:10001
CMD ["training"]
FROM model_base AS inference
COPY --from=inference_deps /app/.venv .venv/
COPY --chmod=u=rwX,go=rX procurement/ml/server.py procurement/ml/
USER 10001:10001
CMD ["inference"]
FROM python AS backend
COPY --from=backend_deps /app/.venv .venv/
COPY --chmod=u=rwX,go=rX procurement/*.py procurement/
COPY --chmod=u=rwX,go=rX procurement/adapters/ procurement/adapters/
COPY --chmod=u=rwX,go=rX procurement/service/ procurement/service/
COPY --chmod=u=rwX,go=rX procurement/transport/ procurement/transport/
COPY --chmod=u=rwX,go=rX procurement/domain/ procurement/domain/
COPY --chmod=u=rwX,go=rX procurement/repository/ procurement/repository/
COPY --chmod=u=rwX,go=rX procurement/ml/__init__.py procurement/ml/ranker.py procurement/ml/
COPY --chmod=u=rwX,go=rX migrations/ migrations/
COPY --chmod=u=rwX,go=rX scripts/__init__.py scripts/start.py scripts/probe.py scripts/monitor.py scripts/observations.py scripts/contract.py scripts/
USER 10001:10001
ENTRYPOINT ["/app/.venv/bin/python","-m","scripts.start"]
CMD ["api"]
FROM postgres:18.7-alpine@sha256:8b91ad9fee480dd9c050dd82285299bd6922db2a7cf19afb00fdb936ec561ce5 AS pg_tools
RUN set -eu; mkdir -p /client/usr/lib /client/etc /client/opt/pg-tools /client/usr/local/bin; \
    cp -L /lib/ld-musl-*.so.1 /client/usr/lib/; \
    echo /opt/pg-tools > "/client/etc/ld-musl-$(uname -m).path"; \
    for tool in /usr/local/bin/pg_dump /usr/local/bin/pg_restore; do \
      cp "$tool" /client/usr/local/bin/; \
      ldd "$tool" | awk '$2=="=>" && $3~/^\// {print $3}' | while read -r lib; do cp -L "$lib" /client/opt/pg-tools/; done; \
    done
FROM backend AS maintenance
COPY --from=pg_tools /client/ /
RUN pg_dump --version && pg_restore --version
COPY --chmod=u=rwX,go=rX scripts/storage.py scripts/provision.py scripts/installation_tls.py scripts/recovery.py scripts/archive.py scripts/tenant.py scripts/resume.py scripts/lifecycle.py scripts/portability.py scripts/
CMD ["provision"]
FROM backend AS laboratory
COPY --chmod=u=rwX,go=rX examples/ examples/
COPY --chmod=u=rwX,go=rX scripts/demo.py scripts/code.py scripts/bootstrap.py scripts/storage.py scripts/
CMD ["bootstrap"]
FROM --platform=$BUILDPLATFORM node:26.3.1-slim@sha256:f9b8bd6c62fcd007c08ce2bb2907485b624b968fd76094445822e0ec14002cf0 AS web_deps
WORKDIR /app
COPY web/package.json web/package-lock.json ./
RUN --mount=type=cache,target=/root/.npm npm ci --ignore-scripts --no-audit --no-fund
COPY web/ ./
RUN npm run build
FROM nginx:1.30.0-alpine@sha256:0272e4604ed93c1792f03695a033a6e8546840f86e0de20a884bb17d2c924883 AS web
COPY --from=web_deps --chmod=u=rwX,go=rX /app/dist/ /srv/cabinet/
COPY --chmod=u=rwX,go=rX deploy/nginx.conf /etc/nginx/nginx.conf
USER nginx
RUN set -eu; for file in /srv/cabinet/* /srv/cabinet/assets/*; do test -r "$file"; done
ENTRYPOINT ["nginx","-g","daemon off;"]
