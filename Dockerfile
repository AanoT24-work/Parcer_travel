FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /app

COPY pyproject.toml README.md ./
COPY travel_parser ./travel_parser
COPY main.py mappings.yaml config.example.yaml ./

RUN pip install --upgrade pip \
    && pip install . \
    && playwright install --with-deps chromium \
    && mkdir -p reports logs

CMD ["python", "main.py", "run-bot"]
