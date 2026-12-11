FROM python:3.14-slim
WORKDIR /app
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
COPY requirements.txt ./
RUN python -m pip install --no-cache-dir -r requirements.txt
COPY api_contract.py app.py github_client.py routes.py ./
USER 65532:65532
HEALTHCHECK --interval=10s --timeout=3s --start-period=5s \
    CMD ["python", "-c", "from urllib.request import urlopen; urlopen('http://127.0.0.1:8080/_service/health', timeout=2).close()"]
CMD ["python", "-m", "uvicorn", "app:app", "--host", "127.0.0.1", "--port", "8080", "--timeout-graceful-shutdown", "6"]
