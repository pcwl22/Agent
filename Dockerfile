FROM python@sha256:b0aed0e0059e9b1527ef57689a7206f32526627b0713e2228a916df62880188a

ARG PIP_VERSION=25.1

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /app

COPY requirements.txt requirements.lock.txt ./
COPY VERSION ./VERSION
RUN python -m pip install --no-cache-dir "pip==$PIP_VERSION" \
    && python -m pip install --no-cache-dir --require-hashes -r requirements.lock.txt

COPY alembic.ini ./
COPY migrations ./migrations
COPY app ./app
COPY rules ./rules
COPY scripts ./scripts

RUN useradd --create-home --uid 10001 contract-agent \
    && mkdir -p /app/data \
    && chown -R contract-agent:contract-agent /app

USER contract-agent

EXPOSE 18080

CMD ["python", "-m", "uvicorn", "app.api:app", "--host", "0.0.0.0", "--port", "18080"]
