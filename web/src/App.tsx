import { NavLink, Route, Routes } from "react-router-dom";
import { api } from "./api";
import { UserSwitcher } from "./components/UserSwitcher";
import { EditRequest } from "./pages/EditRequest";
import { NewRequest } from "./pages/NewRequest";
import { RequestDetail } from "./pages/RequestDetail";
import { RequestList } from "./pages/RequestList";
import { ReviewQueue } from "./pages/ReviewQueue";
import { TargetDetail } from "./pages/TargetDetail";
import { TargetList } from "./pages/TargetList";
import { VersionList } from "./pages/VersionList";
import { VersionMatrix } from "./pages/VersionMatrix";
import { useSession } from "./session";

export function App() {
  const { me, loading, reload } = useSession();
  return (
    <>
      <header className="topbar">
        <span className="brand"><span className="logo" aria-hidden="true" />Hub de migrations</span>
        {me && (
          <nav>
            <NavLink to="/" end>Requisições</NavLink>
            <NavLink to="/requests/new">Nova</NavLink>
            {me.role === "dba" && <NavLink to="/review">Fila do DBA</NavLink>}
            <NavLink to="/versions">Versões</NavLink>
            <NavLink to="/databases">Bancos</NavLink>
            <NavLink to="/matrix">Matriz</NavLink>
          </nav>
        )}
        <div className="who">
          <UserSwitcher />
          {me && <button onClick={() => api.logout().finally(reload)}>Sair</button>}
        </div>
      </header>
      <main>
        {loading ? <p className="muted">Carregando…</p> : !me ? (
          <section className="panel">
            <h1>Entrar</h1>
            <p>Escolha um usuário no topo. No modo dev, o login entra direto, sem GitHub.</p>
          </section>
        ) : (
          <Routes>
            <Route path="/" element={<RequestList />} />
            <Route path="/requests/new" element={<NewRequest />} />
            <Route path="/requests/:id" element={<RequestDetail />} />
            <Route path="/requests/:id/edit" element={<EditRequest />} />
            <Route path="/review" element={<ReviewQueue />} />
            <Route path="/versions" element={<VersionList />} />
            <Route path="/databases" element={<TargetList />} />
            <Route path="/matrix" element={<VersionMatrix />} />
            <Route path="/databases/:id" element={<TargetDetail />} />
            <Route path="*" element={<p>Página não encontrada.</p>} />
          </Routes>
        )}
      </main>
    </>
  );
}
