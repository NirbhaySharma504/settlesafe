# One image for every SettleSafe workload (api, generator, settlement, recon, gate, migrate).
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /srv
COPY requirements.txt .
# OpenSSL 3.5's post-quantum key share makes the TLS ClientHello large; from the Azure VM those handshakes
# to PyPI's CDN time out. Classic curves are used for this download step only (the app makes no TLS calls).
RUN printf 'openssl_conf = init\n[init]\nssl_conf = ssl\n[ssl]\nsystem_default = sys\n[sys]\nGroups = X25519:P-256:P-384\n' \
      > /tmp/openssl-classic.cnf \
 && OPENSSL_CONF=/tmp/openssl-classic.cnf pip install -r requirements.txt \
 && rm /tmp/openssl-classic.cnf

COPY app ./app

ARG GIT_SHA=dev
ARG BUILD_NUMBER=0
ARG IMAGE_TAG=local
ENV GIT_SHA=${GIT_SHA} BUILD_NUMBER=${BUILD_NUMBER} IMAGE_TAG=${IMAGE_TAG}
LABEL org.opencontainers.image.source="https://github.com/NirbhaySharma504/settlesafe" \
      org.opencontainers.image.revision="${GIT_SHA}"

RUN useradd --system --uid 10001 --no-create-home settlesafe
USER 10001
EXPOSE 8000
CMD ["uvicorn", "app.payments_api.main:app", "--host", "0.0.0.0", "--port", "8000", "--no-access-log", "--timeout-graceful-shutdown", "20"]
