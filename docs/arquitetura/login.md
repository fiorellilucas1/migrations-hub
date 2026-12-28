# Login e permissões

Só pelo GitHub, sem usuário e senha nem cadastro pelo login ([`backend/app/auth.py`](../../backend/app/auth.py), [`backend/app/github_oauth.py`](../../backend/app/github_oauth.py)). Em `HUB_AUTH_MODE=github`:

1. **Entrar com GitHub** (`GET /auth/github/login`) manda para a autorização do app do GitHub, com um `state` aleatório num cookie curto (SameSite=Lax, para voltar no redirect do GitHub).
2. No callback, a API confere o `state`, troca o `code` pelo token, lê quem é a pessoa (`GET /user`) e se ela é **membro ativo da org** `HUB_GITHUB_ORG` (`GET /user/memberships/orgs/{org}`). O token é descartado.
3. A pessoa é achada em `auth.users` pelo `github_id` (o login do GitHub pode mudar; o hub atualiza `github_login` e `name`). Se não existe, é criada como **leitor** (`viewer`: só vê) e pede permissão a um DBA ou gestor (`can_manage_users`). Desativada não entra.
4. Tudo certo: cookie `hub_session` (HMAC, 8 h) e volta para o front. Senão, volta para `/login?erro=<state|github|fora_da_org|inativo>` e a tela mostra o motivo.
5. Durante a sessão, a cada `HUB_GITHUB_ORG_RECHECK_MINUTES` (padrão 5), a API reconfere a filiação com a credencial do **próprio GitHub App** ([`backend/app/org_check.py`](../../backend/app/org_check.py)): JWT assinado com a chave privada do app, token da instalação na org e `GET /orgs/{org}/members/{login}`. Quem saiu da org (ou foi desativado em `auth.users`) passa a receber 403 e o front volta para o login com o motivo. Se o GitHub não responder, a sessão segue e a API tenta de novo em 1 minuto.

**Usuário inicial:** `hub-inicial` (`is_bootstrap`), criado pela migration `0015` com todas as permissões, para configurar o pessoal numa instalação nova (local ou FENG). Sem conta no GitHub e sem senha: entra por `GET /auth/bootstrap`, que só funciona enquanto ele existir e estiver ativo, e não passa pela checagem da org. O caminho não tem segredo (decisão do time): enquanto o `hub-inicial` existir, quem o conhece entra como superusuário, então ele deve ser excluído assim que o pessoal estiver configurado; cada uso vai para o log. Por ser de uma migration, não volta.

**Entrar como:** quem tem `auth.users.can_impersonate` (quem mantém o hub; dado por SQL) tem no topo o seletor "Entrar como" e usa o hub como outra pessoa, com as permissões dela, com uma faixa "Você está como X · Voltar". O cookie `hub_as` é assinado para a sessão de quem está por trás e só vale enquanto essa pessoa tiver a permissão. Cada troca vai para o log da API.

**Permissões:** cada pessoa tem um cargo (`auth.cargos`, em `users.cargo`), um papel (`viewer` leitor, `dev` ou `dba`) e permissões próprias em `auth.users`: `can_create` (criar e corrigir requisição), `can_approve` (aprovar, só dba), `can_self_approve` (aprovar a própria requisição, só com `can_approve`), `can_merge` (sem efeito: era fechar versão), `can_deploy_dev`, `can_deploy_stg`, `can_deploy_prod` (deploy e rollback por ambiente do banco), `can_manage_users` (gestor) e `is_active`. O papel decide a Fila do DBA e a reversão de versão. O cargo é o pacote: tem um acesso de base (que vira o papel) e as permissões; dar um cargo a alguém aplica as dele, e mudar um cargo muda todos que o têm. Leitor, dev e dba são cargos fixos (só as permissões mudam); o gestor cria outros ("dba sênior", "dev deploy"). Quem muda tudo isso é o gestor, na tela **Gestão** (`GET`/`PATCH /users` e `/cargos`, [`backend/app/routes/users.py`](../../backend/app/routes/users.py)); cada mudança fica em `auth.user_permission_changes`, e o gestor não muda as próprias permissões. No banco, leitor não pode ter permissão de escrita (`ck_users_viewer_read_only`, `ck_cargos_viewer_read_only`), o papel de quem tem um cargo é o acesso dele (`fk_users_cargo`) e auto-aprovar exige aprovar.

Precisa de um **GitHub App** instalado na org com a permissão *Members: read* (o passo 5 usa a credencial da instalação). Em `HUB_AUTH_MODE=dev` (local e testes) não há GitHub: o login entra direto e o front mostra o seletor de usuário, que não existe no modo github.

---

[← Arquitetura](../arquitetura.md)
