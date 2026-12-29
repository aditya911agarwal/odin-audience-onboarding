FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app
COPY odin/google-ads/requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY odin/shared/*.py ./
COPY odin/google-ads/odin_gads_upload.py ./
USER 65532:65532
CMD ["gunicorn","--bind","0.0.0.0:8080","--workers","1","--threads","2","--timeout","1800","odin_gads_upload:app"]
