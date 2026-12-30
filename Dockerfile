# syntax=docker/dockerfile:1

# ---- base: Python plus a non-root user ------------------------------------------------------
# Pinned by digest, so a rebuild cannot pick up a different image. Dependabot proposes newer ones.
FROM python:3.13-slim-trixie@sha256:8ecf205d1da0963036b80808e1d91b2a92c6eb305ecf9e663b5b4934e33d0f1f AS base
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1
WORKDIR /app
RUN groupadd --system --gid 10001 app \
    && useradd --system --uid 10001 --gid app --home-dir /app --shell /usr/sbin/nologin app

# ---- builder: dependencies in a virtualenv, exact versions with verified hashes --------------
FROM base AS builder
RUN python -m venv /opt/venv
COPY requirements/base.lock requirements/base.lock
RUN /opt/venv/bin/pip install --no-cache-dir --require-hashes -r requirements/base.lock

FROM builder AS test-deps
COPY requirements/dev.lock requirements/dev.lock
RUN /opt/venv/bin/pip install --no-cache-dir --require-hashes -r requirements/dev.lock

# ---- test: dev tools and the tests, never deployed -------------------------------------------
FROM base AS test
ENV PATH="/opt/venv/bin:${PATH}" \
    DJANGO_SETTINGS_MODULE=config.settings.test
COPY --from=test-deps /opt/venv /opt/venv
COPY manage.py pyproject.toml ./
COPY config ./config
COPY apps ./apps
COPY data ./data
COPY tests ./tests
COPY postman ./postman
USER 10001:10001
CMD ["pytest", "-q", "-p", "no:cacheprovider"]

# ---- runtime: what runs in production --------------------------------------------------------
FROM base AS runtime
ENV PATH="/opt/venv/bin:${PATH}" \
    DJANGO_SETTINGS_MODULE=config.settings.prod
COPY --from=builder /opt/venv /opt/venv
COPY manage.py ./
COPY config ./config
COPY apps ./apps
COPY data ./data
# pip is not needed at runtime. The settings need values to load; these exist for this command only.
RUN rm -rf /opt/venv/lib/python3.13/site-packages/pip* /opt/venv/bin/pip* \
           /usr/local/lib/python3.13/site-packages/pip* /usr/local/bin/pip* \
    && DJANGO_SECRET_KEY="$(python -c 'import secrets; print(secrets.token_hex(32))')" \
       DJANGO_ALLOWED_HOSTS=build DATABASE_URL=sqlite:///:memory: REDIS_URL=redis://build:6379/0 \
       python manage.py collectstatic --noinput
USER 10001:10001
EXPOSE 8000
# Threads suit this service: a request mostly waits for the routing server. --preload loads the towns and stations once,
# before the first request, and the workers share that memory. The heartbeat file goes to memory,
# because a slow disk would otherwise make gunicorn kill healthy workers.
CMD ["gunicorn", "config.wsgi:application", "--bind", "0.0.0.0:8000", "--worker-class", "gthread", \
     "--workers", "2", "--threads", "16", "--preload", "--timeout", "30", "--graceful-timeout", "20", \
     "--worker-tmp-dir", "/dev/shm", "--no-control-socket"]
