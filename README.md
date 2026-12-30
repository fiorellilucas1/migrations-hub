# migrations-hub

Protótipo do hub de migrations. O hub cuida do processo de uma migration:
1. alguém pede a mudança no banco, no modo guiado (13 operações com rollback automático) ou em SQL;
2. o hub gera o arquivo do changelog e abre o PR;
3. roda os checks num banco descartável: dry-run, lint (Squawk), aplicar, desfazer e reaplicar;
4. o DBA aprova ou reprova (quem pediu não aprova a própria); aprovada, a requisição vira na hora a próxima versão da linha do escopo dela: `WL 43` no whitelabel, `flamengo 8` num cliente;
5. o DBA aplica as versões nos bancos de destino, em ordem, e desfaz uma versão revertendo para a frente (uma versão nova). A versão de um banco é o par `WL.X` (`43.8`).

O motor que gera, aplica e registra as migrations é o **Liquibase**.

Estado atual: o fluxo inteiro funciona de ponta a ponta, com bancos de destino locais e fictícios. O repositório das migrations é um Git local ou um repositório no GitHub, com PR por requisição (`HUB_GIT_PROVIDER`). Ainda não existem: o cofre de segredos e o deploy em ondas. A tela Diagramas mostra as tabelas e FKs de cada escopo, relidas pelo checker a cada versão nova e uma vez por dia. Os alertas no Discord são regras que o gestor monta em Gestão → Alertas (evento, canal, cargos, pessoas e a mensagem, com prévia) e dependem de um bot configurado no `.env`.

## Começar

```bash
cp .env.example .env
```

No `.env`, preencha `HUB_DB_PASSWORD`, as cinco senhas `HUB_*_DB_PASSWORD` dos serviços, `HUB_SESSION_SECRET` e `HUB_CHECK_DB_PASSWORD`. Depois:

```bash
docker compose up -d --build
```

O `hub-seed` carrega os usuários e os bancos de destino de [`db/seed/dev_seed.sql`](db/seed/dev_seed.sql) a cada subida. Abra o front em `http://127.0.0.1:8080` e escolha o usuário no topo. A API e o Swagger ficam em `http://localhost:8000/docs`. O passo a passo está no [guia de uso](docs/uso.md).

Para rodar todos os testes numa stack descartável:

```bash
scripts/test.sh
```
- jean 

Reconstruir e subir tudo após atualização (o `down` mantém os dados e tira os containers de serviços que mudaram de nome, como o `hub-runner` e o `hub-worker`, que hoje são `hub-checker` e `hub-publisher`): 

docker compose down --remove-orphans
docker compose up -d --build

conferir: 

docker compose ps -a
Esperado: hub-migrate, hub-roles e hub-seed em Exited (0) e os outros 8 em Up. Se algo estiver errado,chama o claude

docker compose logs --tail 50 hub-api


## Documentação

| Documento | Conteúdo |
| --- | --- |
| [Arquitetura](docs/arquitetura.md) | O mapa: as peças, as filas entre elas e onde está cada parte no código. O detalhe de cada parte está em [`docs/arquitetura/`](docs/arquitetura/). É a fonte de verdade da arquitetura |
| [API](docs/api.md) | Autenticação, papéis, erros e cada rota implementada, com exemplos |
| [Uso e testes manuais](docs/uso.md) | Subir, entrar como dev e como DBA, cenários passo a passo, onde olhar e problemas comuns |
| [Desenvolvimento](docs/desenvolvimento.md) | Estrutura do código, variáveis de ambiente, testes, mudar o schema, a API ou o lint |

Referências:
- [`api/openapi.yaml`](api/openapi.yaml): o contrato da API;
- [ERD do hub](https://claude.ai/artifact/3vCQ41hHZqZPpZkr8xM9SV);
- [Fluxo do checker](https://claude.ai/artifact/KrxMG1Rgvtu2XZp1Ma9quW);
- quadro [Protótipo hub de migrations](https://trello.com/b/Yrs4tpc2/prototipo-hub-de-migrations).
