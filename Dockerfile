FROM python:3.12-slim

WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY affinage ./affinage

# Por defecto recolecta. docker-compose hace 'init && collect' en el primer arranque.
CMD ["python", "-m", "affinage", "collect"]
