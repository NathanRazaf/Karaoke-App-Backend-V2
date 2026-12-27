FROM python:3.14-slim
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY . .
# One worker, because the rate limits live in memory. Threads keep a slow YouTube reply from
# holding up everyone else. The long timeout is for startup on a tenth of a CPU.
CMD ["sh", "-c", "python init_db.py && exec gunicorn --workers 1 --threads 8 --timeout 120 --bind 0.0.0.0:${PORT:-10000} app:app"]
