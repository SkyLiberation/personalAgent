FROM python:3.11-slim-bookworm
RUN apt-get update && apt-get install -y --no-install-recommends bubblewrap && rm -rf /var/lib/apt/lists/*
RUN pip install --no-cache-dir uv
WORKDIR /opt/runtime
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project && uv cache clean
ENV PATH="/opt/runtime/.venv/bin:${PATH}" PYTHONDONTWRITEBYTECODE=1 PYTHONUTF8=1 PYTHON_DOTENV_DISABLED=1
RUN mkdir -p /private/data && chown 1000:1000 /private/data
USER 1000:1000
WORKDIR /private/app
