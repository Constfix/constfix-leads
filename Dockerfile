# Official Playwright image: Python + Chromium + system deps already installed.
FROM mcr.microsoft.com/playwright/python:v1.49.0-noble
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 TZ=Europe/London LEADBOT_DATA_DIR=/data
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt && python -m playwright install chromium
COPY leadbot ./leadbot
COPY config ./config
COPY data/seed ./data/seed
COPY docs ./docs
RUN useradd -m -u 10001 leadbot && mkdir -p /data && chown leadbot /data
USER leadbot
CMD ["python", "-m", "leadbot.main", "run"]
