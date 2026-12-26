FROM python:3.13-slim
RUN pip install --no-cache-dir tzdata
WORKDIR /app
COPY server/ .
COPY addon/ addon/
ENV PYTHONUNBUFFERED=1 ADDON_DIR=/app/addon
HEALTHCHECK --interval=1m --start-period=30s CMD ["python", "-c", "import os, urllib.request as u; u.urlopen('http://127.0.0.1:%s/api/status' % (os.environ.get('PORT') or 9985), timeout=5)"]
CMD ["python", "app.py"]
