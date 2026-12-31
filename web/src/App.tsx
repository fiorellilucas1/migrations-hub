import { Navigate, Route, Routes, useLocation } from "react-router-dom";
import { Sidebar } from "./components/Sidebar";
import { ImpersonationBanner } from "./components/UserSwitcher";
import { Diagramas } from "./pages/Diagramas";
import { Home } from "./pages/Home";
import { LocalEnvs } from "./pages/LocalEnvs";
import { Login } from "./pages/Login";
import { EditRequest } from "./pages/EditRequest";
import { Gestao } from "./pages/Gestao";
import { Integrar } from "./pages/Integrar";
import { NewRequest } from "./pages/NewRequest";
import { RequestDetail } from "./pages/RequestDetail";
import { RequestList } from "./pages/RequestList";
import { Status } from "./pages/Status";
import { ReviewQueue } from "./pages/ReviewQueue";
import { TargetDetail } from "./pages/TargetDetail";
import { TargetList } from "./pages/TargetList";
import { VersionDetail } from "./pages/VersionDetail";
import { Versions } from "./pages/Versions";
import { OpenDeploy } from "./pages/TargetDetail";
import { useSession } from "./session";

/** Telas que usam a largura toda do monitor; as outras param numa largura boa de ler. */
const WIDE = /^\/(review|requests\/.+|databases\/.+|diagramas\/.+)/;
/** A tela, sem o id: /databases/3 e /databases/4 são a mesma, e trocar entre elas não anima. O diagrama de um escopo é
 *  uma tela só: o schema, a tabela e o modo no endereço não a remontam. */
const section = (path: string) => path.replace(/^(\/diagramas\/[^/]+)\/.*$/, "$1").replace(/\/(\d+|[^/]*%20[^/]*|WL[^/]*)$/, "/:id");
/** Antes a lista morava em "/": link salvo com filtro continua abrindo a lista. */
const OLD_FILTERS = ["status", "mine", "q"];

export function App() {
  const { me, loading } = useSession();
  const { pathname, search } = useLocation();
  if (loading) return <div className="app-loading" role="status"><span className="shapes" aria-hidden="true"><i /><i /><i /><i /></span><span className="sr-only">Carregando…</span></div>;
  if (!me) return <Login />;
  if (pathname === "/login") return <Navigate to="/" replace />;
  const params = new URLSearchParams(search);
  if (pathname === "/" && OLD_FILTERS.some((k) => params.has(k))) return <Navigate to={`/requests${search}`} replace />;
  return (
    <div className="shell">
      <Sidebar />
      <div className="shell-body">
        <ImpersonationBanner />
        {me.role === "viewer" && (
          <div className="readonly-note" role="note">
            Você tem acesso só de leitura. Para pedir ou corrigir migrations, peça permissão a um DBA ou gestor.
          </div>
        )}
        <main className={WIDE.test(pathname) ? "wide" : undefined}>
          {/* A página entra ao trocar de tela. Trocar de banco ou de versão não conta: a tela continua a mesma. */}
          <div key={section(pathname)} className="page-in">
          <Routes>
            <Route path="/" element={<Home />} />
            <Route path="/requests" element={<RequestList />} />
            <Route path="/requests/new" element={me.can_create ? <NewRequest /> : <Navigate to="/requests" replace />} />
            <Route path="/requests/:id" element={<RequestDetail />} />
            <Route path="/requests/:id/edit" element={<EditRequest />} />
            <Route path="/review" element={<ReviewQueue />} />
            <Route path="/versions" element={<Versions />} />
            <Route path="/versions/:label" element={<VersionDetail />} />
            <Route path="/databases" element={<TargetList />} />
            <Route path="/deploy" element={<OpenDeploy />} />
            <Route path="/diagramas/:scope?/:target?/:mode?" element={<Diagramas />} />
            {/* A Matriz virou parte de Versões: links antigos (e os dos alertas do Discord) continuam valendo. */}
            <Route path="/matrix" element={<Navigate to="/versions" replace />} />
            <Route path="/databases/:id" element={<TargetDetail />} />
            <Route path="/local" element={<LocalEnvs />} />
            <Route path="/gestao" element={me.can_manage_users ? <Gestao /> : <Navigate to="/" replace />} />
            <Route path="/integrar" element={<Integrar />} />
            <Route path="/status" element={me.can_manage_users ? <Status /> : <Navigate to="/" replace />} />
            <Route path="*" element={<p>Página não encontrada.</p>} />
          </Routes>
          </div>
        </main>
      </div>
    </div>
  );
}
