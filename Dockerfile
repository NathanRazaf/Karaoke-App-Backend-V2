FROM python:3.14-slim
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY . .
EXPOSE 5000
# init_db creates the unique access-code and 24h expiry indexes; safe to repeat
CMD ["sh", "-c", "flask init_db && exec gunicorn --bind 0.0.0.0:${PORT:-5000} app:app"]