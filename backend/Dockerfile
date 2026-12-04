FROM python:3.12-slim
WORKDIR /app
RUN pip install --no-cache-dir uv
COPY pyproject.toml ./
COPY pozoga ./pozoga
# extra llm: SDK Claude dla asystenta AI (używany tylko z POZOGA_AI_PROVIDER=anthropic i kluczem)
RUN uv pip install --system --no-cache ".[llm]"
ENV PYTHONUNBUFFERED=1
