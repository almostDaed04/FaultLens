FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

RUN apt-get update \
    && apt-get install -y --no-install-recommends git \
    && rm -rf /var/lib/apt/lists/* \
    && groupadd -r faultlens \
    && useradd -r -g faultlens -d /app -s /sbin/nologin faultlens

WORKDIR /app

COPY services/requirements.txt services/requirements-prod.txt ./services/
RUN pip install -r services/requirements-prod.txt

COPY services ./services
RUN mkdir -p /app/.faultlens && chown -R faultlens:faultlens /app

USER faultlens
EXPOSE 8000

CMD ["sh", "-c", "exec uvicorn services.api.main:app --host 0.0.0.0 --port ${PORT:-8000} --no-proxy-headers"]

