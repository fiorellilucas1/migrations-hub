import { Navigate, NavLink, Route, Routes, useLocation } from "react-router-dom";
import { api } from "./api";
import { Logo } from "./components/Logo";
import { ThemeToggle } from "./components/ThemeToggle";
import { ImpersonationBanner, UserSwitcher } from "./components/UserSwitcher";
import { Login } from "./pages/Login";
import { EditRequest } from "./pages/EditRequest";
import { Gestao } from "./pages/Gestao";
import { Integrar } from "./pages/Integrar";
import { GitTree } from "./pages/GitTree";
import { NewRequest } from "./pages/NewRequest";
import { RequestDetail } from "./pages/RequestDetail";
import { RequestList } from "./pages/RequestList";
import { ReviewQueue } from "./pages/ReviewQueue";
import { TargetDetail } from "./pages/TargetDetail";
import { TargetList } from "./pages/TargetList";
import { VersionMatrix } from "./pages/VersionMatrix";
import { useSession } from "./session";
import { confirmLeave } from "./unsaved";

export function App() {
  const { me, loading, reload, auth } = useSession();
  const { pathname } = useLocation();
  if (loading) return <main><p className="muted">Carregando…</p></main>;
  if (!me) return <Login />;
  if (pathname === "/login") return <Navigate to="/" replace />;
  return (
    <>
      <header className="topbar">
        <span className="brand"><Logo size={26} />Hub de migrations</span>
        <nav onClickCapture={(e) => { if (!e.ctrlKey && !e.metaKey && !e.shiftKey && !confirmLeave()) e.preventDefault(); }}>
          <NavLink to="/" end>Requisições</NavLink>
          {me.can_create && <NavLink to="/requests/new">Nova</NavLink>}
          {me.role === "dba" && <NavLink to="/review">Fila do DBA</NavLink>}
          <NavLink to="/versions">Versões</NavLink>
          <NavLink to="/databases">Bancos</NavLink>
          <NavLink to="/matrix">Matriz</NavLink>
          {me.can_manage_users && <NavLink to="/gestao">Gestão</NavLink>}
          <NavLink to="/integrar">Integrações</NavLink>
        </nav>
        <div className="who">
          <UserSwitcher />
          {!me.impersonated_by && auth.mode !== "dev" && <span className="muted small">{me.github_login}</span>}
          <ThemeToggle />
          <button onClick={() => api.logout().finally(reload)}>Sair</button>
        </div>
      </header>
      <ImpersonationBanner />
      {me.role === "viewer" && (
        <div className="readonly-note" role="note">
          Você tem acesso só de leitura. Para pedir ou corrigir migrations, peça permissão a um DBA ou gestor.
        </div>
      )}
      <main>
        <Routes>
          <Route path="/" element={<RequestList />} />
          <Route path="/requests/new" element={me.can_create ? <NewRequest /> : <Navigate to="/" replace />} />
          <Route path="/requests/:id" element={<RequestDetail />} />
          <Route path="/requests/:id/edit" element={<EditRequest />} />
          <Route path="/review" element={<ReviewQueue />} />
          <Route path="/versions" element={<GitTree />} />
          <Route path="/databases" element={<TargetList />} />
          <Route path="/matrix" element={<VersionMatrix />} />
          <Route path="/databases/:id" element={<TargetDetail />} />
          <Route path="/gestao" element={me.can_manage_users ? <Gestao /> : <Navigate to="/" replace />} />
          <Route path="/integrar" element={<Integrar />} />
          <Route path="*" element={<p>Página não encontrada.</p>} />
        </Routes>
      </main>
    </>
  );
}
