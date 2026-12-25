# Test runner and fake services. Context: the web-app repository; tests are mounted at run time.
FROM ghcr.io/astral-sh/uv:python3.14-bookworm-slim
WORKDIR /srv
COPY pyproject.toml uv.lock ./
RUN uv sync --locked --no-install-project
ENV PATH=/srv/.venv/bin:$PATH PYTHONDONTWRITEBYTECODE=1
