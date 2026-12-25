FROM python:3.14-slim

ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# The app only needs to write to data/articles
RUN useradd --no-create-home app \
    && mkdir -p data/articles \
    && chown app:app data/articles

COPY main.py .
COPY src/ src/

USER app

ENTRYPOINT ["python", "main.py"]
