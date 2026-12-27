FROM node:24-bookworm-slim@sha256:57701ab7c5e907b8a28c043c4ae5dad66156fc2016bc05602f07d688cf2c0202 AS frontend
WORKDIR /web
COPY web/package*.json ./
RUN npm ci --no-audit
COPY web/ .
RUN npm run build

FROM python:3.13-slim@sha256:608ead88b4be5e5f73e861b3fc7cc07076c9565a907051140a252e4d7be36534
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /service/server
COPY server/requirements.txt server/requirements.lock ./
RUN pip install --no-cache-dir --disable-pip-version-check -c requirements.lock -r requirements.txt \
    && pip check && useradd --system --uid 10001 krik
COPY server/alembic.ini ./
COPY server/alembic/ ./alembic/
COPY server/app/ ./app/
COPY --from=frontend /web/dist /service/web/dist
USER krik
EXPOSE 8000
HEALTHCHECK --interval=15s --timeout=4s --start-period=20s CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/api/health',timeout=3)"
CMD ["uvicorn","app.main:app","--host","0.0.0.0","--port","8000","--workers","1","--no-access-log","--no-server-header","--ws-max-size","8192","--ws-max-queue","8","--ws-ping-interval","15","--ws-ping-timeout","15","--timeout-graceful-shutdown","12"]
