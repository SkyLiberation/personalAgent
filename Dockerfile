FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_DEFAULT_TIMEOUT=120

RUN apt-get update && apt-get install -y --no-install-recommends ripgrep && rm -rf /var/lib/apt/lists/*

WORKDIR /app

COPY pyproject.toml README.md LICENSE ./
COPY src ./src
COPY config/feature_flags.toml ./config/feature_flags.toml

RUN --mount=type=cache,target=/root/.cache/pip \
    pip install --retries 10 .

CMD ["uvicorn", "personal_agent.adapters.web.api:create_app", "--factory", "--no-access-log", "--host", "0.0.0.0", "--port", "8000"]
