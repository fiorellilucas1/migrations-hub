# Repositório de changelogs (Git)

O repositório de changelogs é um Git bare no volume `hub-git`: o publisher (branches) e a API (aprovação, na `main`)
escrevem; o checker e o deployer só leem. O código fala com ele pela interface `GitProvider`
([`backend/app/git/base.py`](../../backend/app/git/base.py)), com dois providers escolhidos por `HUB_GIT_PROVIDER`:

- `local` ([`backend/app/git/local.py`](../../backend/app/git/local.py)): só o volume. É o padrão em desenvolvimento e nos testes.
- `github` ([`backend/app/git/github.py`](../../backend/app/git/github.py)): o repositório fica no GitHub, com um PR por requisição, e o volume é o espelho dele.

Com o GitHub:

- **`main`**: o hub busca do GitHub antes de escrever; o commit vai primeiro para o GitHub e depois para o espelho.
- **Branches das requisições**: só vão do hub para o GitHub. Um push de alguém na branch do PR não entra no merge, que junta o commit que o hub gerou e testou.
- **Checker e deployer**: leem só o espelho. Não têm a chave do GitHub e continuam funcionando se ele cair.
- **Merge**: sempre pelo hub. O GitHub marca o PR como mergeado quando o commit chega na `main`.

A credencial é a do GitHub App (token da instalação, só para esse repositório), na API e no publisher.

O que fica no repositório:

| Caminho | O que é | Quem escreve |
| --- | --- | --- |
| `main` | as versões aprovadas | a API, ao aprovar (`merge --no-ff`) |
| `migration/<id>-<slug>` | a branch de cada requisição | o publisher, ao publicar (e de novo a cada correção) |
| `changelogs/changelog.yaml` | a lista das versões, na ordem de aplicação | a API, junto com a versão nova |
| `baselines/<escopo>.sql` | a v0 de cada escopo (ver [Escopos, v0 e versões](escopos-e-versoes.md)) | a API, ao cadastrar o escopo |

---

[← Arquitetura](../arquitetura.md)
