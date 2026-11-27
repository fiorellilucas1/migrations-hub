# Imagem do runner de checks: Liquibase 5.0.4 (Java 21, Ubuntu 24.04) + driver do Postgres
# + Python 3.12, cliente do Postgres 16 (pg_dump, pg_restore, psql) e git. Sem acesso ao Docker.
FROM liquibase/liquibase:5.0.4

RUN lpm add postgresql --global

USER root
RUN apt-get update \
    && apt-get install -y --no-install-recommends python3 python3-venv postgresql-client-16 git \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app
RUN python3 -m venv /opt/venv && chown -R liquibase:liquibase /opt/venv /app
ENV PATH="/opt/venv/bin:${PATH}"
COPY --chown=liquibase:liquibase pyproject.toml ./
COPY --chown=liquibase:liquibase app ./app
RUN pip install --no-cache-dir ".[test]"
COPY --chown=liquibase:liquibase tests ./tests

USER liquibase
ENTRYPOINT []
CMD ["python", "-m", "app.runner"]
