FROM python:3.12-slim

WORKDIR /app

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    EXAM_DATABASE=/data/database.db \
    PORT=32220

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY app.py db.py questions.csv ./
COPY static ./static
COPY templates ./templates
COPY tools ./tools

RUN mkdir -p /data

EXPOSE 32220

CMD ["sh", "-c", "gunicorn -w 2 --threads 4 -b 0.0.0.0:${PORT:-32220} app:app"]
