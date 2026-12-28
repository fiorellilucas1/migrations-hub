# Imagem do checker e do deployer: Liquibase 5.0.4 (Java 21, Ubuntu 24.04) + driver do Postgres
# + Python 3.12, cliente do Postgres 16 (pg_dump, pg_restore, psql), git e o Squawk (lint de migrations).
# Sem acesso ao Docker.
FROM liquibase/liquibase:5.0.4

# Squawk: binário do release oficial, com versão fixa e o sha256 publicado no release conferido no build.
ARG SQUAWK_VERSION=2.74.0
ARG SQUAWK_SHA256=ad69ad8c5dc3791a2cf30b8682ae80d626530e2842279ef4ec4fd75f0d104b69

RUN lpm add postgresql --global

USER root
RUN apt-get update \
    && apt-get install -y --no-install-recommends python3 python3-venv postgresql-client-16 git \
    && rm -rf /var/lib/apt/lists/*
RUN curl -fsSL -o /usr/local/bin/squawk \
      "https://github.com/sbdchd/squawk/releases/download/v${SQUAWK_VERSION}/squawk-linux-musl-x64" \
    && echo "${SQUAWK_SHA256}  /usr/local/bin/squawk" | sha256sum -c - \
    && chmod 0755 /usr/local/bin/squawk

WORKDIR /app
RUN python3 -m venv /opt/venv && chown -R liquibase:liquibase /opt/venv /app
ENV PATH="/opt/venv/bin:${PATH}"
COPY --chown=liquibase:liquibase pyproject.toml ./
COPY --chown=liquibase:liquibase app ./app
RUN pip install --no-cache-dir ".[test]"
COPY --chown=liquibase:liquibase tests ./tests

USER liquibase
ENTRYPOINT []
CMD ["python", "-m", "app.checker"]
