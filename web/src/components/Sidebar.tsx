import { useEffect, useState, type MouseEvent } from "react";
import { Link, NavLink, useLocation } from "react-router-dom";
import { api } from "../api";
import { useSession } from "../session";
import { confirmLeave } from "../unsaved";
import { Icon, type IconName } from "./Icon";
import { Logo } from "./Logo";
import { GitHubAvatar } from "./Person";
import { ThemeToggle } from "./ThemeToggle";
import { UserSwitcher } from "./UserSwitcher";

const POLL_MS = 60_000;

/** Quantas requisições esperam o DBA: relê ao trocar de tela e a cada minuto com a aba à vista. */
function useQueueCount(enabled: boolean) {
  const { pathname } = useLocation();
  const [count, setCount] = useState<number | null>(null);
  useEffect(() => {
    if (!enabled) { setCount(null); return; }
    let alive = true;
    const load = () => {
      if (document.hidden) return;
      api.requestCounts().then((r) => { if (alive) setCount(r.counts.awaiting_dba ?? 0); }).catch(() => {});
    };
    load();
    const t = setInterval(load, POLL_MS);
    return () => { alive = false; clearInterval(t); };
  }, [enabled, pathname]);
  return count;
}

/** `also`: outro caminho que faz parte desta tela (o banco, dentro de Versões). */
function Item({ to, also, icon, label, end, count }: { to: string; also?: string; icon: IconName; label: string; end?: boolean; count?: number | null }) {
  const { pathname } = useLocation();
  return (
    <NavLink to={to} end={end} className={({ isActive }) => (isActive || (also && pathname.startsWith(also)) ? "active" : undefined)}>
      <Icon name={icon} />{label}
      {!!count && <span key={count} className="side-count" title={`${count} esperando o DBA`} aria-hidden="true">{count}</span>}
    </NavLink>
  );
}

/** Com edição não salva, pergunta antes de trocar de tela (abrir em outra aba não perde nada). */
function guardLeave(e: MouseEvent) {
  if (!e.ctrlKey && !e.metaKey && !e.shiftKey && !confirmLeave()) { e.preventDefault(); e.stopPropagation(); }
}

/** Menu lateral. Em tela estreita vira uma faixa no topo, com o menu rolando de lado. */
export function Sidebar() {
  const { me, reload, auth } = useSession();
  const queue = useQueueCount(me?.role === "dba");
  if (!me) return null;
  return (
    <aside className="side">
      <Link to="/" className="brand" onClickCapture={guardLeave}><Logo size={30} />Hub de migrations</Link>
      <nav aria-label="Principal" onClickCapture={guardLeave}>
        <Item to="/" end icon="home" label="Início" />
        <span className="side-group">Pedidos</span>
        <Item to="/requests" icon="requests" label="Requisições" />
        {me.role === "dba" && <Item to="/review" icon="queue" label="Fila do DBA" count={queue} />}
        <span className="side-group">Entregas</span>
        <Item to="/versions" icon="versions" label="Versões" />
        <Item to="/deploy" also="/databases/" icon="deploy" label="Deploy" />
        <Item to="/diagramas" icon="diagram" label="Diagramas" />
        <span className="side-group">Desenvolvimento</span>
        <Item to="/local" icon="databases" label="Ambientes locais" />
        <span className="side-group">Configuração</span>
        {me.can_manage_users && <Item to="/gestao" icon="people" label="Gestão" />}
        <Item to="/integrar" icon="plug" label="Integrações" />
        {me.can_manage_users && <Item to="/status" icon="pulse" label="Status" />}
      </nav>
      <div className="side-user">
        <span className="side-me">
          {/* No modo dev o github_id é inventado: a foto seria de um desconhecido. */}
          <GitHubAvatar id={auth.mode === "dev" ? null : me.github_id} login={me.github_login} />
          {(me.impersonated_by || auth.mode === "dev") ? null : <span className="ellipsis" title={me.github_login}>{me.github_login}</span>}
          <UserSwitcher />
        </span>
        <span className="side-tools">
          <ThemeToggle />
          <button type="button" onClick={() => api.logout().finally(reload)}><Icon name="exit" size={15} />Sair</button>
        </span>
      </div>
    </aside>
  );
}
