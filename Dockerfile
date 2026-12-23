FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    TASKNOTES_GLANCE_HOST=0.0.0.0 \
    TASKNOTES_GLANCE_PORT=8787 \
    TASKNOTES_GLANCE_VAULT=/vault

WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY glance_tasknotes ./glance_tasknotes

EXPOSE 8787
# The vault is written to as whatever user the container runs as, so run it as the user that owns your notes
# (see `user:` in docker-compose.yml). Without a key the service refuses to start on 0.0.0.0.
HEALTHCHECK --interval=30s --timeout=5s --start-period=10s \
    CMD python -c "import os,urllib.request as u; u.urlopen('http://127.0.0.1:%s/health' % os.environ.get('TASKNOTES_GLANCE_PORT','8787'), timeout=4)" || exit 1
CMD ["python", "-m", "glance_tasknotes"]
