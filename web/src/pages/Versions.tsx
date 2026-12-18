import { useEffect, useMemo, useState } from "react";
import { Link, useLocation, useSearchParams } from "react-router-dom";
import { api } from "../api";
import { Icon } from "../components/Icon";
import { ChoicePills } from "../components/ChoicePills";
import { ShowMore, useShowMore } from "../components/Pager";
import { SkeletonRows } from "../components/Skeleton";
import { fitFont } from "../fit";
import { groupName } from "../release";
import { banksOf, envsOf, versionGroups, type Bank, type VersionGroup } from "../rollout";
import { covers, SHARED } from "../scope";
import type { VersionMatrix } from "../types";

const STEP = 20;
/** O último cliente escolhido: Versões abre nele. */
const LAST = "hub.versions.client";

/**
 * As versões em colunas: uma por ambiente, que sobe até onde ele chegou. Com um cliente, cada coluna é um banco e o
 * topo dela diz a versão (o par WL.X) e leva ao banco. Cada linha abre a página da versão. Cliente e busca ficam na URL;
 * sem cliente na URL, abre no último escolhido.
 */
export function Versions() {
  const [params, setParams] = useSearchParams();
  const [matrix, setMatrix] = useState<VersionMatrix | null>(null);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => { api.versionMatrix().then(setMatrix).catch((e) => setError(e.message)); }, []);
  const set = (key: string, value: string) => {
    const next = new URLSearchParams(params);
    if (value) next.set(key, value); else next.delete(key);
    setParams(next, { replace: true });
  };

  const clients = [...new Set(matrix?.targets.map((t) => t.client))];
  const asked = params.get("client") ?? localStorage.getItem(LAST) ?? "";
  const client = clients.includes(asked) ? asked : clients[0] ?? "";
  useEffect(() => { if (client) localStorage.setItem(LAST, client); }, [client]);
  const mine = matrix?.targets.filter((t) => t.client === client) ?? [];
  const behind = mine.find((t) => t.pending_count) ?? mine.at(-1);

  return (
    <>
      <div className="page-title"><h1>Versões</h1>
        {behind && <Link className="button primary" to={`/databases/${behind.id}`}><Icon name="deploy" size={16} />Subir ou desfazer</Link>}</div>
      {error && <div className="alert bad" role="alert">{error}</div>}
      {!matrix ? !error && <section className="panel list"><SkeletonRows rows={6} /></section> : <>
        <div className="v-filters">
          {clients.length > 0 && <ChoicePills list label="Cliente" options={clients} value={client} onPick={(c) => set("client", c)} />}
          <label className="v-search">Buscar
            <input type="search" placeholder="WL 43, #442, título" value={params.get("q") ?? ""} onChange={(e) => set("q", e.target.value)} />
          </label>
        </div>
        <Columns key={client} matrix={matrix} client={client} search={params.get("q") ?? ""} />
      </>}
    </>
  );
}

/** Tela estreita (celular): as colunas dos ambientes encolhem e o título da versão desce para baixo do nome. */
const NARROW = "(max-width: 640px)";
function useNarrow() {
  const [narrow, setNarrow] = useState(() => window.matchMedia?.(NARROW).matches ?? false);
  useEffect(() => {
    const m = window.matchMedia?.(NARROW);
    if (!m) return;
    const on = () => setNarrow(m.matches);
    m.addEventListener("change", on);
    return () => m.removeEventListener("change", on);
  }, []);
  return narrow;
}

function Columns({ matrix, client, search }: { matrix: VersionMatrix; client: string; search: string }) {
  const { search: from } = useLocation();
  const narrow = useNarrow();
  const targets = client ? matrix.targets.filter((t) => t.client === client) : matrix.targets;
  const envs = envsOf(targets);
  const groups = useMemo(() => versionGroups(matrix), [matrix]);
  const q = search.trim().toLowerCase();
  const rows = groups
    .filter((g) => !client || covers(g.items[0].scope, client))
    .filter((g) => !q || [groupName(g), `#${g.items[0].request_id}`, g.items[0].title].some((s) => s.toLowerCase().includes(q)));
  const list = useShowMore(rows, STEP);
  const at = (e: string) => targets.filter((t) => t.environment === e);
  const cells = list.shown.map((g) => envs.map((e) => column(banksOf(g, at(e)))));

  if (!groups.length) return <section className="panel"><p className="muted" style={{ margin: 0 }}>Nenhuma versão ainda.</p></section>;
  return (
    <section className="panel vc" aria-label="Versões por ambiente">
      <div className="vc-scroll" style={{ ["--envs" as string]: envs.length }}>
        <div className="vc-grid vc-head">
          <div><strong>{client || "Versões"}</strong><span className="muted">a coluna sobe até onde o ambiente chegou</span></div>
          {envs.map((e) => {
            const banks = at(e), one = client ? banks[0] : null, ok = banks.filter((t) => !t.pending_count).length;
            const [wl, own] = one ? (one.current_release ?? "0.0").split(".") : [];
            const note = one ? (one.pending_count ? `${one.pending_count === 1 ? "falta" : "faltam"} ${one.pending_count}` : "em dia") : "bancos em dia";
            const body = <><span className="muted">{e}</span>
              <span className="vc-pair mono" style={{ fontSize: fitFont(one ? one.current_release ?? "0.0" : `${ok}/${banks.length}`, narrow ? 60 : 100, 26) }}>{one ? <>{wl}<i>.{own}</i></> : <>{ok}<i>/{banks.length}</i></>}</span>
              <span className="muted small">{note}</span></>;
            return one ? <Link key={e} to={`/databases/${one.id}`} aria-label={`${one.client}/${e}: ${one.current_release ?? "nenhuma versão"}, ${note}`}>{body}</Link>
              : <div key={e}>{body}</div>;
          })}
        </div>
        {!rows.length && <p className="muted">Nada encontrado.</p>}
        <ol className="vc-rows">
          {list.shown.map((g, i) => (
            <li key={g.key} className="vc-grid enter" style={{ ["--i" as string]: Math.min(i, 12) }}>
              <Link className="vc-row" to={g.label ? `/versions/${encodeURIComponent(g.label)}` : `/requests/${g.items[0].request_id}`} state={{ from }}>
                <VersionName g={g} /><span className="vc-title">{g.items[0].title}</span><span className="muted small">#{g.items[0].request_id}</span>
              </Link>
              {cells[i].map((c, k) => {
                // A ponta da coluna é arredondada onde a barra começa e onde acaba.
                const top = !cells[i - 1]?.[k].filled, end = !cells[i + 1]?.[k].filled && !(i === cells.length - 1 && list.hidden > 0);
                return <div key={envs[k]} className="vc-cell" role="img" aria-label={`${envs[k]}: ${c.label}`}>
                  <span className={`${c.kind} ${envs[k]}${c.filled && top ? " top" : ""}${c.filled && end ? " end" : ""}`}>{c.text && <b>{c.text}</b>}</span></div>;
              })}
            </li>
          ))}
        </ol>
        <ShowMore hidden={list.hidden} step={STEP} what="versões" onClick={list.more} />
      </div>
    </section>
  );
}

export const VersionName = ({ g }: { g: VersionGroup }) =>
  <strong className={`mono vc-name ${g.items[0].scope === SHARED ? "" : "own"}`}>{groupName(g)}</strong>;

type Column = { kind: "all" | "some" | "none"; filled: boolean; text: string; label: string };

/** Quanto da versão já chegou no ambiente: em todos os bancos, em parte deles ou em nenhum. */
function column(banks: Bank[]): Column {
  const n = banks.filter((b) => b.state === "applied").length, of = banks.length;
  const failed = banks.some((b) => b.state === "failed"), running = banks.some((b) => b.state === "running");
  const kind = of && n === of ? "all" : n ? "some" : "none";
  const extra = failed ? "falhou" : running ? "rodando" : "";
  return { kind, filled: kind !== "none", text: extra || (kind === "some" ? `${n}/${of}` : ""),
    label: (of === 1 ? (n ? "aplicada" : "falta") : of ? `${n} de ${of} bancos` : "não se aplica") + (extra && `, ${extra}`) };
}
