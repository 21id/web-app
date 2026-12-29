# Test runner and fake services. Context: the web-app repository; tests are mounted at run time.
FROM ghcr.io/astral-sh/uv:python3.14-bookworm-slim@sha256:7cf77f594be8042dab6daa9fe326f90962252268b4f120a7f5dccce4d947e6c1
WORKDIR /srv
COPY pyproject.toml uv.lock ./
RUN uv sync --locked --no-install-project
ENV PATH=/srv/.venv/bin:$PATH PYTHONDONTWRITEBYTECODE=1
