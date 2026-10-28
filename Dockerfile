FROM python@sha256:c3d81d25b3154142b0b42eb1e61300024426268edeb5b5a26dd7ddf64d9daf28

ARG PIP_VERSION=25.1

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /app

COPY requirements.txt requirements.lock.txt ./
COPY VERSION ./VERSION
COPY security ./security
COPY scripts/apply_nltk_patch.py ./scripts/apply_nltk_patch.py
RUN python -m pip install --no-cache-dir "pip==$PIP_VERSION" \
    && python -m pip install --no-cache-dir --require-hashes -r requirements.lock.txt \
    && python scripts/apply_nltk_patch.py \
    && python -m unittest security.nltk_backport.regression -q \
    && python -m pip check

COPY alembic.ini ./
COPY migrations ./migrations
COPY app ./app
COPY rules ./rules
COPY knowledge ./knowledge
# Runtime and operational entry points only. Experiments and release preparation
# run from the checkout with their own dependencies.
COPY scripts/runtime_database.py scripts/provision_tenant.py scripts/repair_production_rule_baseline.py scripts/ingest_knowledge.py ./scripts/

RUN useradd --create-home --uid 10001 contract-agent \
    && mkdir -p /app/data \
    && chown -R contract-agent:contract-agent /app

USER contract-agent

EXPOSE 18080

CMD ["python", "-m", "uvicorn", "app.api:app", "--host", "0.0.0.0", "--port", "18080"]
