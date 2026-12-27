# Agente dos ambientes locais: roda no PC de cada pessoa, com o socket do Docker montado. Liquibase 5.0.4 (o mesmo do
# deployer) + driver do Postgres + Python e psql 16. Só biblioteca padrão do Python.
# O agente roda como root por causa do socket; o psql e o Liquibase, que executam arquivos vindos do hub, rodam como o
# usuário `liquibase`, sem acesso a ele (ver agent.py).
FROM liquibase/liquibase:5.0.4

RUN lpm add postgresql --global

USER root
RUN apt-get update \
    && apt-get install -y --no-install-recommends python3 postgresql-client-16 \
    && rm -rf /var/lib/apt/lists/*

COPY agent.py test_agent.py /agent/
ENTRYPOINT []
CMD ["python3", "-I", "-u", "/agent/agent.py"]
