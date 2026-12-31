import { useEffect, useMemo, useState } from "react";
import { Link, useParams } from "react-router-dom";
import { api, ApiError } from "../api";
import { SkeletonRows } from "../components/Skeleton";
import { Diagram } from "../diagram/Diagram";
import { readSchema } from "../diagram/model";
import { SHARED } from "../scope";
import { usePageTitle } from "../title";
import type { ScopeItem, ScopeSchema } from "../types";

/** Tabelas e FKs de cada escopo cadastrado no hub (o whitelabel e os clientes), para qualquer papel. Os dados são os que o checker já lê a cada versão nova. */
export function Diagramas() {
  const { scope } = useParams();
  if (!scope) return <Scopes />;
  return <ScopeDiagram key={scope} scope={scope} />;
}

const SEARCH_FROM = 9;
const plain = (s: string) => s.toLowerCase().normalize("NFD").replace(/[\u0300-\u036f]/g, "");

function Scopes() {
  usePageTitle("Diagramas");
  const [items, setItems] = useState<ScopeItem[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [q, setQ] = useState("");
  useEffect(() => {
    let alive = true;
    api.listScopes().then((r) => { if (alive) setItems(r.items.filter((s) => s.configured)); }).catch((e) => { if (alive) setError(e.message); });
    return () => { alive = false; };
  }, []);
  const shown = items?.filter((s) => plain(s.scope).includes(plain(q.trim())));

  return (
    <>
      <div className="page-title"><div><h1>Diagramas</h1><p>As tabelas e FKs de cada escopo cadastrado no hub. Escolha um para ver.</p></div></div>
      {error && <div className="alert bad">{error}</div>}
      {!items && !error && <section className="panel list"><SkeletonRows rows={3} /></section>}
      {items && !items.length && <section className="panel"><p className="muted list-empty">Nenhum escopo cadastrado ainda. O gestor cadastra em Gestão, na aba Escopos.</p></section>}
      {items && items.length >= SEARCH_FROM && <input type="search" className="dg-client-search" aria-label="Buscar escopo" placeholder="Buscar escopo" value={q} onChange={(e) => setQ(e.target.value)} />}
      {!!shown?.length && (
        <ul className="dg-clients">
          {shown.map(({ scope, schema_ready }) => {
            const body = <><span className="dg-initials" aria-hidden="true">{scope.slice(0, 2)}</span><strong>{scope}</strong>{!schema_ready && <span className="muted small">Ainda não foi lido</span>}</>;
            return <li key={scope}>{schema_ready ? <Link className="panel" to={`/diagramas/${encodeURIComponent(scope)}`}>{body}</Link> : <div className="panel">{body}</div>}</li>;
          })}
        </ul>
      )}
      {!!items?.length && !shown?.length && <p className="muted list-empty">Nenhum escopo com esse nome.</p>}
    </>
  );
}

function ScopeDiagram({ scope }: { scope: string }) {
  usePageTitle(`Diagrama de ${scope}`);
  const [loaded, setLoaded] = useState<{ own: ScopeSchema; shared: ScopeSchema | null } | null>(null);
  const [error, setError] = useState<{ text: string; missing: boolean } | null>(null);
  useEffect(() => {
    let alive = true;
    // O whitelabel só serve para marcar o que é exclusivo do cliente: sem ele o diagrama funciona igual.
    // Só escopo cadastrado, também para quem abre pelo endereço.
    api.listScopes()
      .then((r) => { if (!r.items.some((s) => s.scope === scope && s.configured)) throw new Error(`O escopo ${scope} não está cadastrado no hub.`); })
      .then(() => Promise.all([api.scopeSchema(scope), scope === SHARED ? null : api.scopeSchema(SHARED).catch(() => null)]))
      .then(([own, shared]) => { if (alive) setLoaded({ own, shared }); })
      .catch((e) => { if (alive) setError({ text: e.message, missing: e instanceof ApiError && e.status === 404 }); });
    return () => { alive = false; };
  }, [scope]);
  const data = useMemo(() => loaded && readSchema(loaded.own, loaded.shared), [loaded]);

  if (loaded && data?.tables.length) return <Diagram scope={scope} data={data} source={loaded.own} />;
  return (
    <>
      <div className="page-head"><span className="crumb"><Link to="/diagramas">Diagramas</Link></span><h1>{scope}</h1></div>
      {error && !error.missing && <div className="alert bad">{error.text}</div>}
      {!loaded && !error && <section className="panel list"><SkeletonRows /></section>}
      {(error?.missing || loaded) && (
        <section className="panel"><p className="muted list-empty">{loaded ? "O schema deste escopo ainda não tem tabelas." : "O schema deste escopo ainda não foi lido. O checker lê sozinho quando a fila de checks esvazia."}{" "}
          <Link to="/diagramas">Ver os outros escopos</Link></p></section>
      )}
    </>
  );
}
