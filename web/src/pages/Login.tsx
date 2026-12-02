import { useSearchParams } from "react-router-dom";
import { api } from "../api";
import { Logo } from "../components/Logo";
import { ThemeToggle } from "../components/ThemeToggle";
import { UserSwitcher } from "../components/UserSwitcher";
import { useSession } from "../session";

/** Motivos que o callback do GitHub manda em `?erro=` (ver GET /auth/github/callback). */
const ERRORS: Record<string, string> = {
  fora_da_org: "Sua conta do GitHub não é membro da organização. Peça acesso a um DBA.",
  inativo: "Seu acesso ao hub está desativado. Fale com um DBA.",
  state: "O login expirou ou foi interrompido. Tente de novo.",
  github: "Não deu para falar com o GitHub agora. Tente de novo em instantes.",
  inicial: "O usuário inicial não existe mais (foi excluído ou desativado). Entre com o GitHub.",
};

/** Padrão geométrico do fundo (quartos de círculo, quadrados e triângulos), bem transparente. */
function Pattern() {
  return (
    <svg className="login-pattern" viewBox="0 0 680 440" preserveAspectRatio="xMidYMid slice" aria-hidden="true">
      <path d="M0 0h70a70 70 0 0 1-70 70z" /><rect x="140" y="0" width="70" height="70" />
      <path d="M280 70a70 70 0 0 1 70-70v70z" /><circle cx="455" cy="35" r="35" /><path d="M560 0l70 70h-70z" />
      <path d="M70 70h70v70z" /><path d="M630 140h50V70z" /><path d="M0 210a70 70 0 0 0 70-70H0z" />
      <path d="M560 210a70 70 0 0 1 70-70v70z" /><rect x="0" y="300" width="70" height="70" />
      <path d="M70 440a70 70 0 0 1 70-70v70z" /><path d="M140 370l70 70h-70z" />
      <path d="M490 440a70 70 0 0 0 70-70h-70z" /><rect x="610" y="370" width="70" height="70" /><path d="M560 300h70v70z" />
    </svg>
  );
}

function GitHubMark() {
  return (
    <svg viewBox="0 0 16 16" width="18" height="18" aria-hidden="true" fill="currentColor">
      <path d="M8 0a8 8 0 0 0-2.53 15.59c.4.07.55-.17.55-.38v-1.33c-2.23.48-2.7-1.07-2.7-1.07-.36-.92-.89-1.17-.89-1.17-.73-.5.06-.49.06-.49.8.06 1.23.83 1.23.83.71 1.22 1.87.87 2.33.66.07-.52.28-.87.5-1.07-1.78-.2-3.65-.89-3.65-3.95 0-.87.31-1.59.82-2.15-.08-.2-.36-1.02.08-2.12 0 0 .67-.21 2.2.82a7.6 7.6 0 0 1 4 0c1.53-1.04 2.2-.82 2.2-.82.44 1.1.16 1.92.08 2.12.51.56.82 1.27.82 2.15 0 3.07-1.87 3.75-3.65 3.95.29.25.54.73.54 1.48v2.2c0 .21.15.46.55.38A8 8 0 0 0 8 0z" />
    </svg>
  );
}

/** Tela de entrada: só "Entrar com GitHub". No modo dev, também o seletor de usuário. */
export function Login() {
  const { auth, denied } = useSession();
  const [params] = useSearchParams();
  const code = params.get("erro");
  // ?erro= vem do callback do GitHub; `denied`, de uma sessão que perdeu o acesso (403 no /me).
  const error = code ? ERRORS[code] ?? "Não deu para entrar. Tente de novo." : denied;
  return (
    <div className="login-page">
      <Pattern />
      <div className="login-theme"><ThemeToggle /></div>
      <section className="login-card" aria-labelledby="login-title">
        <Logo size={64} />
        <h1 id="login-title">Hub de migrations</h1>
        <p className="login-sub">Pedir, checar, aprovar e aplicar migrations.</p>
        {error && <div className="alert bad" role="alert">{error}</div>}
        <a className="button github" href={api.githubLoginUrl}><GitHubMark />Entrar com GitHub</a>
        {auth.mode === "dev" && (
          <div className="login-dev">
            <UserSwitcher label="Entrar como (dev)" />
          </div>
        )}
        <p className="login-foot">Sem acesso? <strong>Fale com um DBA</strong></p>
      </section>
    </div>
  );
}
