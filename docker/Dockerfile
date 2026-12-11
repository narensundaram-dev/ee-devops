FROM python:3.14-slim
WORKDIR /app
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
COPY requirements.txt ./
RUN python -m pip install --no-cache-dir -r requirements.txt
COPY gist_api/ ./gist_api/
USER 65532:65532
HEALTHCHECK --interval=10s --timeout=3s --start-period=5s \
    CMD ["python", "-c", "from urllib.request import urlopen; urlopen('http://127.0.0.1:8080/_service/health', timeout=2).close()"]
CMD ["python", "-m", "uvicorn", "gist_api.main:app", "--host", "127.0.0.1", "--port", "8080", "--timeout-graceful-shutdown", "6"]
