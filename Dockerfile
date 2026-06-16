# Один образ на все процессы: конкретный entrypoint задаёт command
# compose-сервиса (python -m app.<...>.worker / app.api / alembic).
FROM ghcr.io/astral-sh/uv:python3.12-bookworm-slim

ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    PYTHONUNBUFFERED=1

WORKDIR /app

# Сначала только манифесты: слой зависимостей кэшируется отдельно от кода.
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project

COPY src/ src/
COPY alembic.ini ./
COPY alembic/ alembic/
COPY scripts/ scripts/
# pyproject объявляет readme = "README.md" — нужен hatchling'у при сборке пакета.
COPY README.md ./
RUN uv sync --frozen --no-dev

ENV PATH="/app/.venv/bin:$PATH"

RUN useradd --create-home app
USER app

CMD ["python", "-m", "app.api"]
