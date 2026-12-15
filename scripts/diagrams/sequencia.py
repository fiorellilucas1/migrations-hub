"""O fluxo do hub em sequência, etapa por etapa. As etapas (STEPS) são a fonte única das duas saídas:

    python3 scripts/diagrams/sequencia.py > docs/img/sequencia.svg             # imagem (SVG)
    python3 scripts/diagrams/sequencia.py --mermaid > docs/img/sequencia.mmd   # Mermaid: o Notion e o GitHub
                                                                               # desenham como diagrama, com zoom
"""
import re
import sys
from html import escape

LANES = ["Pessoa / front", "Claude (MCP)", "hub-api", "hub-db", "hub-worker", "hub-git", "hub-runner", "check-db", "hub-deployer", "banco de destino", "hub-notifier", "Discord"]
X = {name: 120 + i * 205 for i, name in enumerate(LANES)}
W = 120 + (len(LANES) - 1) * 205 + 120

# (título, cor, mensagens). Mensagem: (de, para, texto); de == para desenha uma seta para o próprio serviço.
STEPS = [
    ("1. Login", "#3b5bdb", [
        ("Pessoa / front", "hub-api", "GET /auth/github/login → 302 para o GitHub (state em cookie)"),
        ("Pessoa / front", "hub-api", "GET /auth/github/callback?code&state (volta do GitHub)"),
        ("hub-api", "hub-api", "GitHub: troca o code, GET /user, membro ativo da org? (token descartado)"),
        ("hub-api", "hub-db", "users por github_id: novo vira leitor; ativo?; atualiza login e nome"),
        ("hub-api", "Pessoa / front", "302 + cookie hub_session (HMAC, 8 h) | /login?erro=<motivo>"),
        ("Pessoa / front", "hub-api", "GET /me: papel e permissões (can_create, can_merge, can_deploy_*, gestor)"),
    ]),
    ("2. Criar requisição", "#3b5bdb", [
        ("Pessoa / front", "hub-api", "GET /scopes, /scopes/{escopo}/schema: escolhe o escopo e navega pelo schema (v0 + versões, lido pelo runner, 4b)"),
        ("hub-api", "hub-db", "scope_schema (colunas, índices, FKs, sequências)"),
        ("Pessoa / front", "hub-api", "POST /requests/preview (enquanto preenche): o arquivo gerado, sem gravar"),
        ("Pessoa / front", "hub-api", "POST /requests (pede can_create; escopo whitelabel ou cliente; guiado: 13 operações | SQL + rollback)"),
        ("hub-api", "hub-api", "generate(): YAML do changeset, com os fatos das colunas (rollback do default e da PK)"),
        ("hub-api", "hub-db", "INSERT requests (created_via = web; awaiting_publish | generation_failed)"),
    ]),
    ("2b. Criar pelo MCP (Claude Code, Cursor, VS Code)", "#1971c2", [
        ("Pessoa / front", "hub-api", "Integrações → Integrar a IA: POST /me/tokens → chave hub_... (aparece uma vez)"),
        ("hub-api", "hub-db", "INSERT api_tokens (só o SHA-256)"),
        ("Claude (MCP)", "hub-api", "POST /api/v1/mcp (Bearer hub_...): listar_escopos, descrever_schema"),
        ("hub-api", "hub-db", "a cada ferramenta: chave válida, dono ativo (e na org); last_used_at"),
        ("Claude (MCP)", "hub-api", "previa_requisicao → erros | preview_id (HMAC do conteúdo)"),
        ("Claude (MCP)", "hub-api", "criar_requisicao(requisicao, preview_id), depois da confirmação da pessoa"),
        ("hub-api", "hub-db", "INSERT requests (created_via = mcp); segue na etapa 3"),
    ]),
    ("3. Publicar no Git", "#2f9e44", [
        ("hub-worker", "hub-db", "pega requests awaiting_publish (SKIP LOCKED)"),
        ("hub-worker", "hub-git", "push branch migration/<id>-<slug> (commit da pessoa)"),
        ("hub-worker", "hub-db", "INSERT migrations + check_runs queued; status awaiting_checks"),
    ]),
    ("4. Checar", "#e8590c", [
        ("hub-runner", "hub-db", "pega check_runs queued (SKIP LOCKED); status checking"),
        ("hub-runner", "hub-git", "git show: arquivos da main + do PR"),
        ("hub-runner", "check-db", "CREATE DATABASE run_<id> TEMPLATE main_<escopo>_<v0>_v<N> (a v0 + as versões do escopo)"),
        ("hub-runner", "check-db", "Liquibase: update (o que falta da main), update-sql → lint (Squawk + irreversible)"),
        ("hub-runner", "check-db", "update, rollback-count-sql (guarda), rollback-count, update"),
        ("hub-runner", "hub-db", "result + status: awaiting_dba | rejected (+ decisão automática)"),
    ]),
    ("4b. Estado do schema por escopo (runner com a fila vazia)", "#e8590c", [
        ("hub-runner", "hub-db", "escopos (cadastrados e de requisições) sem estado, com a main mudada ou com v0 nova"),
        ("hub-runner", "hub-git", "git show main:baselines/<escopo>.sql (a v0) e os arquivos das versões"),
        ("hub-runner", "check-db", "baseline_<sha> (a v0) → main_<escopo>_<v0>_v<N>: liquibase update (whitelabel or <cliente>)"),
        ("hub-runner", "check-db", "lê o pg_catalog: colunas (tipo, nulo, default, PK), índices, FKs, sequências"),
        ("hub-runner", "hub-db", "UPSERT scope_schema (columns, objects, main_version)"),
    ]),
    ("5. Revisão do DBA", "#9c36b5", [
        ("Pessoa / front", "hub-api", "POST /migrations/{id}/decisions (quatro olhos; irreversível pede confirmação)"),
        ("hub-api", "hub-db", "INSERT decisions (aprovar exige o check em dia)"),
        ("hub-api", "hub-db", "aprovada: versão da demanda (releases): a aberta, um patch se já fechou, própria sem demanda"),
        ("hub-api", "hub-git", "push main: merge --no-ff (o changelog.yaml só muda sem demanda)"),
        ("hub-api", "hub-db", "release_id, merge_commit_sha; status merged; testa de novo as outras da mesma versão"),
    ]),
    ("6. Fechar a versão", "#c92a2a", [
        ("Pessoa / front", "hub-api", "POST /releases/{id}/close (pede can_merge)"),
        ("hub-api", "hub-db", "já testada inteira sobre a main de agora? Fecha na hora. Senão, status closing"),
        ("hub-runner", "check-db", "closing: aplica, desfaz e reaplica a versão inteira sobre a main"),
        ("hub-runner", "hub-db", "checked_main, ou open com close_error"),
        ("hub-worker", "hub-db", "versão 1.N e um version_number por requisição, na ordem em que entraram"),
        ("hub-worker", "hub-git", "commit na main: changelogs/changelog.yaml"),
        ("hub-worker", "hub-db", "testa de novo as requisições que partiam da main antiga"),
    ]),
    ("7. Deploy (linear: até a versão N)", "#0c8599", [
        ("Pessoa / front", "hub-api", "GET /target-databases/{id}/pending (prévia: SQL do check e o motivo se fora da ordem)"),
        ("Pessoa / front", "hub-api", "POST /deployments {target_database_id, to_version, override_reason?}"),
        ("hub-api", "hub-db", "regras: can_deploy_<env>; ordem dev → stg → prod (409 com o motivo; DBA fura com motivo)"),
        ("hub-api", "hub-db", "INSERT deployments queued, um por versão (override_reason quando furou a ordem)"),
        ("hub-deployer", "hub-db", "pega deployments queued (SKIP LOCKED + lock do banco); running; decifra a senha"),
        ("hub-deployer", "banco de destino", "databasechangelog: já aplicada?"),
        ("hub-deployer", "hub-git", "git show <merge_commit_sha>:<arquivo>"),
        ("hub-deployer", "banco de destino", "liquibase update (whitelabel or <cliente>)"),
        ("hub-deployer", "hub-db", "succeeded | failed (+ canceled nas seguintes), log"),
    ]),
    ("8. Reverter uma versão (para a frente)", "#5f3dc4", [
        ("Pessoa / front", "hub-api", "POST /versions/{n}/revert"),
        ("hub-api", "hub-db", "INSERT requests 'Reverte vN' (SQL = rollback da versão, reverts_version = N)"),
        ("hub-api", "hub-api", "segue as etapas 3 a 7: vira a versão N+k e vai para os bancos na ordem"),
    ]),
    ("9. Rollback de emergência (só o banco, sem requisição)", "#868e96", [
        ("Pessoa / front", "hub-api", "POST /target-databases/{id}/rollback {to_version} (pede can_deploy_<env>)"),
        ("hub-api", "hub-db", "INSERT deployments rollback, da maior para a menor"),
        ("hub-deployer", "banco de destino", "liquibase rollback-count --count=1"),
        ("hub-deployer", "hub-db", "succeeded | failed, log: a versão volta a ser pendente"),
    ]),
    ("10. Gestão (só gestor: can_manage_users)", "#e67700", [
        ("Pessoa / front", "hub-api", "GET /users?q&page (8 por página, busca por login ou nome)"),
        ("Pessoa / front", "hub-api", "PATCH /users {changes} (cargo e chaves acumuladas, em lote)"),
        ("hub-api", "hub-api", "regras: cargo aplica as permissões dele, leitor sem escrita, aprovar só dba, gestor não mexe em si"),
        ("hub-api", "hub-db", "UPDATE users + INSERT user_permission_changes (uma transação: tudo ou nada)"),
        ("Pessoa / front", "hub-api", "Gestão → Cargos: GET/POST /cargos, PATCH|DELETE /cargos/{key}"),
        ("hub-api", "hub-db", "UPDATE cargos + todos que têm o cargo (cada campo em user_permission_changes)"),
    ]),
    ("11. Escopos e bancos (só gestor: Gestão → Escopos)", "#e67700", [
        ("Pessoa / front", "hub-api", "POST /admin/scopes {name, sql}: o escopo (whitelabel ou cliente) e a v0 (dump só de schema)"),
        ("hub-api", "hub-git", "commit na main: baselines/<escopo>.sql (a v0 é fixa: não há como trocar)"),
        ("hub-api", "hub-db", "INSERT scopes + baselines (uma v0 por escopo); scope_schema refeito pelo runner (4b)"),
        ("Pessoa / front", "hub-api", "POST /admin/target-databases {client = escopo, ambiente, host, porta, banco, usuário, senha}"),
        ("hub-api", "hub-db", "INSERT target_databases (escopo precisa existir; senha cifrada com HUB_SECRETS_KEY)"),
    ]),
    ("12. Alertas no Discord (hub-notifier)", "#5865f2", [
        ("Pessoa / front", "hub-api", "Integrações → Discord: GET /me/discord/link → 302 para o Discord (OAuth2 identify, state assinado)"),
        ("Pessoa / front", "hub-api", "GET /me/discord/callback?code&state: troca o code, GET /users/@me (token descartado)"),
        ("hub-api", "hub-db", "UPDATE users: discord_user_id, discord_username (uma conta do Discord por pessoa)"),
        ("Pessoa / front", "hub-api", "Gestão → Alertas: GET /alerts/catalog, /alerts/discord (canais, cargos, emojis), POST /alerts/rules"),
        ("hub-api", "hub-db", "INSERT alert_rules (evento, filtros, canal, cargos, pessoas, DMs, template da mensagem)"),
        ("hub-api", "hub-db", "em cada etapa do fluxo (requisição, deploy, drift, permissões): INSERT alert_events na mesma transação, só se há regra ativa"),
        ("hub-notifier", "hub-db", "pega alert_events não processados (SKIP LOCKED), cruza com as regras e os filtros"),
        ("hub-notifier", "hub-db", "INSERT notifications: uma entrega de canal e uma por DM, com a mensagem pronta"),
        ("hub-notifier", "Discord", "manda cada entrega (Components V2 ou embed) | DM fechada: só um aviso no canal do sistema, 1x/dia"),
        ("hub-notifier", "hub-db", "sent | nova tentativa com espera (429, rede) | failed (4xx ou depois de 8)"),
        ("hub-notifier", "hub-db", "no horário útil, para cada regra queue.dba_stale: Fila do DBA parada há mais de N h úteis? (lock consultivo)"),
        ("hub-notifier", "Discord", "lembrete no canal da regra; UPSERT dba_queue_reminders (por regra)"),
    ]),
]

def svg() -> str:
    ROW, HEAD, PAD = 34, 32, 14
    out = []
    y = 96
    boxes = []
    for title, color, msgs in STEPS:
        top = y
        y += HEAD
        rows = []
        for m in msgs:
            rows.append((y, m))
            y += ROW + (10 if m[0] == m[1] else 0)
        y += PAD
        boxes.append((top, y, title, color, rows))
        y += 16
    H = y + 20

    out.append(f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {W} {H}" width="{W}" height="{H}" '
               'font-family="-apple-system, BlinkMacSystemFont, \'Segoe UI\', Helvetica, Arial, sans-serif">')
    out.append("<title>Fluxo do hub em sequência</title>")
    out.append("<desc>Mensagens entre a pessoa (front), um cliente de IA pelo MCP, os serviços do hub e os bancos: login, "
               "criar a requisição pela tela (navegando pelo schema, com a prévia) ou pelo MCP (chave pessoal e prévia "
               "obrigatória), publicar no Git, o estado do schema por escopo (v0 + versões), checar (com o lint e a captura do SQL de rollback), revisão "
               "do DBA, merge, deploy linear até a versão N na ordem dev → stg → prod, reverter uma versão para a frente (uma requisição que vira "
               "versão nova), o rollback de emergência, só no banco, e a tela Gestão, onde o gestor muda as permissões e "
               "cadastra os escopos (com a v0) e os bancos de cada escopo.</desc>")
    out.append("""<style>
.bg{fill:#ffffff}.lane{fill:#eef2ff;stroke:#4c6ef5;stroke-width:1.5}.lname{fill:#1f2328;font-size:15px;font-weight:700}
.life{stroke:#adb5bd;stroke-width:1;stroke-dasharray:4 4}.lbl{fill:#1f2328;font-size:12.5px}.arrow{stroke:#495057;stroke-width:1.4;fill:none}
.head{fill:#495057}.stitle{font-size:14px;font-weight:700}
@media (prefers-color-scheme: dark){.bg{fill:#0d1117}.lane{fill:#16223b;stroke:#6d8cff}.lname,.lbl{fill:#e6edf3}.life{stroke:#484f58}.arrow{stroke:#9198a1}.head{fill:#9198a1}}
</style>""")
    out.append('<defs><marker id="a" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="8" markerHeight="8" orient="auto-start-reverse">'
               '<path class="head" d="M0,0 L10,5 L0,10 z"/></marker></defs>')
    out.append(f'<rect class="bg" x="0" y="0" width="{W}" height="{H}"/>')
    for top, bottom, title, color, rows in boxes:
        out.append(f'<rect x="14" y="{top}" width="{W - 28}" height="{bottom - top}" rx="10" fill="{color}" fill-opacity="0.05" '
                   f'stroke="{color}" stroke-opacity="0.45"/>')
        out.append(f'<text class="stitle" x="30" y="{top + 21}" fill="{color}">{escape(title)}</text>')
    for name in LANES:
        x = X[name]
        out.append(f'<line class="life" x1="{x}" y1="70" x2="{x}" y2="{H - 10}"/>')
        out.append(f'<rect class="lane" x="{x - 92}" y="24" width="184" height="46" rx="8"/>')
        out.append(f'<text class="lname" x="{x}" y="53" text-anchor="middle">{escape(name)}</text>')
    for top, bottom, title, color, rows in boxes:
        for ry, (a, b, text) in rows:
            xa, xb = X[a], X[b]
            if a == b:
                out.append(f'<path class="arrow" d="M{xa},{ry + 10} h44 v16 h-40" marker-end="url(#a)"/>')
                out.append(f'<text class="lbl" x="{xa + 52}" y="{ry + 22}">{escape(text)}</text>')
                continue
            out.append(f'<line class="arrow" x1="{xa}" y1="{ry + 14}" x2="{xb + (-4 if xb > xa else 4)}" y2="{ry + 14}" marker-end="url(#a)"/>')
            out.append(f'<text class="lbl" x="{min(xa, xb) + 10}" y="{ry + 8}">{escape(text)}</text>')
    out.append("</svg>")
    return "\n".join(out)


# Mermaid: um apelido curto por participante; cada etapa é um bloco colorido com o título numa nota.
ALIAS = {"Pessoa / front": "P", "Claude (MCP)": "AI", "hub-api": "API", "hub-db": "DB", "hub-worker": "W", "hub-git": "GIT",
         "hub-runner": "R", "check-db": "CDB", "hub-deployer": "D", "banco de destino": "TDB", "hub-notifier": "N",
         "Discord": "DC"}


def _mm_text(t: str) -> str:
    """Texto de mensagem seguro no Mermaid: sem ';' (separa comandos) e com <, >, # e chaves como entidades."""
    t = t.replace(";", ",").replace("#", "#35;").replace("<", "#lt;").replace(">", "#gt;")
    return t.replace("{", "#123;").replace("}", "#125;")


def _rgba(hex_color: str, alpha: float) -> str:
    r, g, b = (int(hex_color[i:i + 2], 16) for i in (1, 3, 5))
    return f"rgba({r}, {g}, {b}, {alpha})"


def mermaid() -> str:
    out = ["sequenceDiagram", "    autonumber"]
    for name, alias in ALIAS.items():
        out.append(f"    participant {alias} as {name}")
    first, last = ALIAS["Pessoa / front"], ALIAS[LANES[-1]]
    for title, color, msgs in STEPS:
        out.append(f"    rect {_rgba(color, 0.12)}")
        out.append(f"        Note over {first},{last}: {_mm_text(title)}")
        for a, b, text in msgs:
            out.append(f"        {ALIAS[a]}->>{ALIAS[b]}: {_mm_text(text)}")
        out.append("    end")
    return "\n".join(out)


if __name__ == "__main__":
    print(mermaid() if "--mermaid" in sys.argv else svg())
