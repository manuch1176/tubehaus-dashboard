FROM python:3.13-slim
RUN useradd --system --uid 10001 dashboard && mkdir -p /data && chown dashboard /data
WORKDIR /app
COPY app.py backfill.py ipcheck.py index.html ./
USER dashboard
EXPOSE 8080
HEALTHCHECK --interval=60s --timeout=5s CMD ["python3", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8080/healthz', timeout=4)"]
CMD ["python3", "-u", "app.py"]
