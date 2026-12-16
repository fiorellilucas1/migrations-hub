# migrations-hub

Protótipo do hub de migrations. O hub cuida do processo de uma migration:
1. alguém pede a mudança no banco, no modo guiado (13 operações com rollback automático) ou em SQL;
2. o hub gera o arquivo do changelog e abre o PR;
3. roda os checks num banco descartável: dry-run, lint (Squawk), aplicar, desfazer e reaplicar;
4. o DBA aprova ou reprova (quem pediu não aprova a própria); aprovada, a requisição já entra na versão aberta da demanda do Jira, como um commit numa branch;
5. fechar a versão é o merge: o hub testa a versão inteira sobre a `main` atual e dá o número dela;
6. o DBA aplica as versões nos bancos de destino, em ordem, e desfaz uma versão revertendo para a frente (uma versão nova).

O motor que gera, aplica e registra as migrations é o **Liquibase**.

Estado atual: o fluxo inteiro funciona de ponta a ponta, com bancos de destino locais e fictícios. O repositório das migrations é um Git local ou um repositório no GitHub, com PR por requisição (`HUB_GIT_PROVIDER`). Ainda não existem: o cofre de segredos e o deploy em ondas. Os alertas no Discord são regras que o gestor monta em Gestão → Alertas (evento, canal, cargos, pessoas e a mensagem, com prévia) e dependem de um bot configurado no `.env`.

## Começar

```bash
cp .env.example .env
```

No `.env`, preencha `HUB_DB_PASSWORD`, `HUB_SESSION_SECRET` e `HUB_CHECK_DB_PASSWORD`. Depois:

```bash
docker compose up -d --build
```

O `hub-seed` carrega os usuários e os bancos de destino de [`db/seed/dev_seed.sql`](db/seed/dev_seed.sql) a cada subida. Abra o front em `http://127.0.0.1:8080` e escolha o usuário no topo. A API e o Swagger ficam em `http://localhost:8000/docs`. O passo a passo está no [guia de uso](docs/uso.md).

Para rodar todos os testes numa stack descartável:

```bash
scripts/test.sh
```
- jean 

Reconstruir e subir tudo após atualização: 

docker compose up -d --build

conferir: 

docker compose ps -a
Esperado: hub-migrate e hub-seed em Exited (0) e os outros 8 em Up. Se algo estiver errado,chama o claude

docker compose logs --tail 50 hub-api


## Documentação

| Documento | Conteúdo |
| --- | --- |
| [Arquitetura (resumo)](docs/arquitetura.md) | Componentes, ciclo da requisição, fluxo do runner e onde está cada parte no código. A documentação completa da arquitetura é a página do Notion "Hub de migrations: arquitetura" |
| [API](docs/api.md) | Autenticação, papéis, erros e cada rota implementada, com exemplos |
| [Uso e testes manuais](docs/uso.md) | Subir, entrar como dev e como DBA, cenários passo a passo, onde olhar e problemas comuns |
| [Desenvolvimento](docs/desenvolvimento.md) | Estrutura do código, variáveis de ambiente, testes, mudar o schema, a API ou o lint |

Referências:
- [`api/openapi.yaml`](api/openapi.yaml): o contrato da API;
- [ERD do hub](https://claude.ai/artifact/3vCQ41hHZqZPpZkr8xM9SV);
- [Fluxo do checker](https://claude.ai/artifact/KrxMG1Rgvtu2XZp1Ma9quW);
- quadro [Protótipo hub de migrations](https://trello.com/b/Yrs4tpc2/prototipo-hub-de-migrations).
