# Один образ для бота, админки и загрузки демо-данных: код у них общий, отличается только команда
FROM python:3.12-slim
COPY --from=ghcr.io/astral-sh/uv:0.9 /uv /bin/uv
ENV UV_LINK_MODE=copy UV_COMPILE_BYTECODE=1 PYTHONUNBUFFERED=1 PATH=/srv/.venv/bin:$PATH
WORKDIR /srv
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev
COPY app ./app
# app/data - общий том бота и админки (фото клиентов)
RUN useradd --uid 1000 app && mkdir -p app/data/uploads && chown -R app app/data
USER app
