FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app
RUN apt-get update && apt-get install -y --no-install-recommends gnupg && rm -rf /var/lib/apt/lists/*
COPY odin/decryption/requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY odin/shared/*.py ./
COPY odin/decryption/odin_decryption.py ./
USER 65532:65532
CMD ["gunicorn","--bind","0.0.0.0:8080","--workers","1","--threads","1","--timeout","300","odin_decryption:app"]
