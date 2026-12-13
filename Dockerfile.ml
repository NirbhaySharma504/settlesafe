# settlesafe-ml: ml-service with the model artifacts baked in (PLAN §4.11). Tag: <risk-version>-<testsel-version>.
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1 PIP_DISABLE_PIP_VERSION_CHECK=1
WORKDIR /srv
COPY requirements.txt requirements-ml.txt ./
# classic TLS curves for the PyPI download only (see Dockerfile)
RUN printf 'openssl_conf = init\n[init]\nssl_conf = ssl\n[ssl]\nsystem_default = sys\n[sys]\nGroups = X25519:P-256:P-384\n' \
      > /tmp/openssl-classic.cnf \
 && OPENSSL_CONF=/tmp/openssl-classic.cnf pip install -r requirements.txt -r requirements-ml.txt \
 && rm /tmp/openssl-classic.cnf
COPY app ./app
COPY ml ./ml
RUN rm -rf ml/data && useradd --system --uid 10001 --no-create-home settlesafe
ARG MODEL_VERSION=dev
ENV MODEL_VERSION=${MODEL_VERSION} SERVICE_NAME=ml-service
USER 10001
EXPOSE 8090
CMD ["uvicorn", "ml.service.main:app", "--host", "0.0.0.0", "--port", "8090", "--no-access-log"]
