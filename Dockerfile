FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    UV_LINK_MODE=copy

WORKDIR /app
COPY --from=ghcr.io/astral-sh/uv:latest /uv /uvx /bin/

COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev

COPY . .
RUN uv run python manage.py collectstatic --noinput

EXPOSE 7860

CMD ["sh", "-c", "uv run python manage.py migrate --noinput && uv run python manage.py loaddata demo_cases || true && uv run gunicorn config.wsgi:application --bind 0.0.0.0:7860 --workers 2 --threads 4 --timeout 180"]
