FROM python:3.14-slim
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY . .
EXPOSE 5000
# One worker, because the rate limits live in memory. Threads keep a slow YouTube reply
# from holding up everyone else.
# init_db creates the unique access-code and 24h expiry indexes; safe to repeat
CMD ["sh", "-c", "flask init_db && exec gunicorn --workers 1 --threads 8 --bind 0.0.0.0:${PORT:-5000} app:app"]