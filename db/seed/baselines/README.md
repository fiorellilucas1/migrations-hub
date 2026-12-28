# Baselines por escopo (transição)

O normal agora é registrar a baseline no repositório de changelogs: `scripts/set-baseline.sh <escopo> <arquivo>`
(ver docs/uso.md, seção 6). Esta pasta vale só para o escopo que ainda não tem baseline registrada.

Pasta padrão de `HUB_BASELINES_DIR`, montada só leitura no `hub-checker` em `/baselines`. Aqui fica só este
README: baselines de verdade (dumps de schema) ficam numa pasta sua, fora do repositório, e o `.env` aponta
para ela.

| Arquivo | Usado por |
| --- | --- |
| `whitelabel.sql` ou `whitelabel.dump` | migrations `whitelabel`, e as `client:<nome>` sem arquivo próprio |
| `client-<nome>.sql` ou `client-<nome>.dump` | migrations `client:<nome>` |

`.sql` é SQL puro (`psql`); `.dump` é `pg_dump -Fc --schema-only` (`pg_restore`). Se a pasta não tem `whitelabel`,
vale a baseline única de `HUB_BASELINE_FILE`. O resultado de cada check diz qual baseline foi usada.

Gerar um dump só de schema de um banco local:

```bash
pg_dump -Fc --schema-only --no-owner --no-privileges -h localhost -p 15100 -U <usuario> -d <banco> -f client-teste.dump
```

Uma migration `whitelabel` é checada só contra a `whitelabel`, não contra a de cada cliente (fica para depois).
