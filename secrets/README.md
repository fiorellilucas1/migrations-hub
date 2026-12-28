# secrets/

Pasta local, fora do Git (só este README é versionado), montada **só leitura** na `hub-api` e no `hub-publisher` em `/run/hub-secrets`.

| Arquivo | O que é | Variável no `.env` |
| --- | --- | --- |
| `github-app.pem` | Chave privada do GitHub App do login (página do app → *Credentials* → *Key pairs* → *New key*) | `HUB_GITHUB_APP_PRIVATE_KEY_FILE=/run/hub-secrets/github-app.pem` |

A API usa a chave para reconferir, durante a sessão, se a pessoa ainda é membro da org (ver `backend/app/org_check.py`).
Com `HUB_GIT_PROVIDER=github`, a API e o publisher também a usam para o push e os PRs (ver `backend/app/git/github.py`).
Nunca commite nem mande essa chave por chat: quem tem a chave age como o app.
