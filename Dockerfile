FROM ghcr.io/astral-sh/uv:python3.14-bookworm-slim
WORKDIR /srv
COPY pyproject.toml uv.lock ./
RUN uv sync --locked --no-dev --no-install-project
COPY web21 web21
USER 65532
CMD [".venv/bin/uvicorn", "web21.main:app", "--host", "0.0.0.0", "--port", "8000", "--no-access-log", "--no-proxy-headers"]
