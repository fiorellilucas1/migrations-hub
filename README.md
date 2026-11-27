# migrations-hub

Protótipo do hub de migrations. O hub cuida do processo de uma migration:
1. alguém pede a mudança no banco;
2. o hub gera o arquivo do changelog;
3. abre o PR;
4. roda os checks num banco descartável;
5. o DBA aprova ou reprova.

O motor que gera, aplica e registra as migrations é o **Liquibase**.

Estado atual: **requisição → geração → PR → checks → aprovação do DBA**. Merge, versões, deploy em ondas e avisos no Discord ainda não existem.

## Começar

```bash
cp .env.example .env
```

No `.env`, preencha `HUB_DB_PASSWORD`, `HUB_SESSION_SECRET` e `HUB_CHECK_DB_PASSWORD`. Depois:

```bash
docker compose up -d --build
```

```bash
docker compose exec -T hub-db sh -c 'psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" -v ON_ERROR_STOP=1' < db/seed/dev_seed.sql
```

Para entrar, abra `http://localhost:8000/api/v1/auth/github/login`. O login cai num 404, porque ainda não há front, mas a sessão já foi criada. Depois use `http://localhost:8000/docs`, ou siga o [guia de uso](docs/uso.md).

Para rodar todos os testes numa stack descartável:

```bash
scripts/test.sh
```

## Documentação

| Documento | Conteúdo |
| --- | --- |
| [Arquitetura](docs/arquitetura.md) | Serviços, ciclo de vida da requisição, filas, geração, Git, fluxo do checker, banco, segurança e o que ainda não existe |
| [API](docs/api.md) | Autenticação, papéis, erros e cada rota implementada, com exemplos |
| [Uso e testes manuais](docs/uso.md) | Subir, entrar como dev e como DBA, cenários passo a passo, onde olhar e problemas comuns |
| [Desenvolvimento](docs/desenvolvimento.md) | Estrutura do código, variáveis de ambiente, testes, mudar o schema, a API ou o lint |

Referências:
- [`api/openapi.yaml`](api/openapi.yaml): o contrato da API;
- [ERD do hub](https://claude.ai/artifact/3vCQ41hHZqZPpZkr8xM9SV);
- [Fluxo do checker](https://claude.ai/artifact/KrxMG1Rgvtu2XZp1Ma9quW);
- quadro [Protótipo hub de migrations](https://trello.com/b/Yrs4tpc2/prototipo-hub-de-migrations).
