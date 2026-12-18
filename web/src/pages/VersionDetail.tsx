import { useCallback, useEffect, useState } from "react";
import { Link, useLocation, useNavigate, useParams, useSearchParams } from "react-router-dom";
import { SkeletonRows } from "../components/Skeleton";
import { api } from "../api";
import { Icon } from "../components/Icon";
import { Pager } from "../components/Pager";
import { useSession } from "../session";
import { usePageTitle } from "../title";
import { banksOf, deployLink, envsOf, pickEnv, STATE, versionGroups, type Bank } from "../rollout";
import { describeScope } from "../scope";
import type { GitBranch, Release, VersionMatrix } from "../types";

const PER_PAGE = 12;
const DONE_SHOWN = 12;
const POLL_MS = 5000;
const when = (s: string) => new Date(s).toLocaleString("pt-BR", { day: "2-digit", month: "2-digit", hour: "2-digit", minute: "2-digit" });

/** Uma versão: quanto já chegou em cada ambiente, em que bancos falta (cada um leva ao deploy) e o que tem nela. */
export function VersionDetail() {
  const label = useParams().label ?? "";
  return <Version label={label} />;
}

function Version({ label }: { label: string }) {
  const navigate = useNavigate();
  const from = (useLocation().state as { from?: string } | null)?.from ?? "";   // os filtros da lista, para voltar neles
  const { me } = useSession();
  const [params, setParams] = useSearchParams();
  const [matrix, setMatrix] = useState<VersionMatrix | null>(null);
  const [release, setRelease] = useState<Release | null>(null);
  const [branches, setBranches] = useState<GitBranch[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [message, setMessage] = useState<string | null>(null);
  const [confirm, setConfirm] = useState(false);
  const [search, setSearch] = useState("");
  const [page, setPage] = useState(1);
  const [allDone, setAllDone] = useState(false);
  usePageTitle(`Versão ${label}`);
  // Trocar de versão não recria a tela (a matriz é a mesma): só zera o que era da versão anterior.
  useEffect(() => { setRelease(null); setMessage(null); setConfirm(false); setSearch(""); setPage(1); setAllDone(false); }, [label]);

  const load = useCallback(() => api.versionMatrix().then((m) => { setMatrix(m); setError(null); }).catch((e) => setError(e.message)), []);
  useEffect(() => { load(); }, [load]);
  // Quem aprovou e as reversões são complemento: sem eles, a página ainda mostra os bancos.
  useEffect(() => {
    api.listReleases().then((r) => setRelease(r.items.find((x) => x.label === label) ?? null)).catch(() => {});
    api.gitTree().then((t) => setBranches(t.branches)).catch(() => {});
  }, [label]);

  const group = matrix && versionGroups(matrix).find((g) => g.label === label);
  const banks = group ? banksOf(group, matrix.targets) : [];
  const running = banks.some((b) => b.state === "running");
  useEffect(() => {
    if (!running) return;
    const t = setInterval(load, POLL_MS);
    return () => clearInterval(t);
  }, [running, load]);

  if (!matrix) return error ? <div className="alert bad" role="alert">{error}</div> : <section className="panel list"><SkeletonRows rows={5} /></section>;
  const back = <span className="crumb"><Link to={`/versions${from}`}>Versões</Link> / {label}</span>;
  if (!group) return <>{back}<p>Versão {label} não encontrada.</p></>;

  const envs = envsOf(banks.map((b) => b.target));
  const env = pickEnv(params.get("env"), envs);
  const here = banks.filter((b) => b.target.environment === env);
  const missing = here.filter((b) => b.state !== "applied");
  const done = here.filter((b) => b.state === "applied");
  const found = missing.filter((b) => b.target.client.toLowerCase().includes(search.trim().toLowerCase()));
  const at = Math.min(page, Math.max(1, Math.ceil(found.length / PER_PAGE)));
  const pick = (e: string) => {
    const next = new URLSearchParams(params);
    next.set("env", e);
    setParams(next, { replace: true, state: { from } });
    setPage(1); setSearch(""); setAllDone(false);
  };

  const mine = branches.filter((b) => b.release_id === group.releaseId);
  const reverts = mine.find((b) => b.reverts_release_label)?.reverts_release_label;
  const revertedBy = mine.find((b) => b.reverted_by_release)?.reverted_by_release;
  const revertRequest = branches.find((b) => b.reverts_release_id === group.releaseId && b.status !== "rejected");

  async function revert() {
    setMessage(null);
    try { navigate(`/requests/${(await api.revertRelease(group!.releaseId!)).id}`); }
    catch (e) { setMessage((e as Error).message); setConfirm(false); }
  }

  return (
    <>
      <div className="page-head">
        {back}
        <h1>{label} <span className="v-subject">{group.items[0].title}</span></h1>
      </div>
      {error && <div className="alert warn" role="status">Não deu para atualizar: {error}</div>}
      <div className="timeline-layout v-detail">
        <section className="panel v-panel" aria-label="Onde já chegou">
          <h2>Onde já chegou</h2>
          {!envs.length && <p className="muted" style={{ margin: 0 }}>Nenhum banco de destino recebe esta versão.</p>}
          <div className="v-envs" role="group" aria-label="Ambiente">
            {envs.map((e) => <EnvCard key={e} env={e} banks={banks.filter((b) => b.target.environment === e)} on={e === env} onPick={() => pick(e)} />)}
          </div>
          {envs.length > 0 && <>
            <div className="v-missing-head">
              <h3>{missing.length ? `Falta em ${missing.length} ${missing.length === 1 ? "banco" : "bancos"} de ${env}` : `Já está em todos os bancos de ${env}`}</h3>
              {missing.length > PER_PAGE && <input type="search" aria-label="Buscar cliente" placeholder="Buscar cliente" value={search}
                onChange={(e) => { setSearch(e.target.value); setPage(1); }} />}
            </div>
            {missing.length > 0 && !found.length && <p className="muted" style={{ margin: 0 }}>Nenhum cliente com esse nome falta em {env}.</p>}
            <ul className="v-banks" aria-label={`Falta em ${env}`}>
              {found.slice((at - 1) * PER_PAGE, at * PER_PAGE).map((b) => <BankCard key={b.target.id} bank={b} label={label} />)}
            </ul>
            {found.length > PER_PAGE && <Pager page={at} perPage={PER_PAGE} total={found.length} onPage={setPage} />}
            {done.length > 0 && <>
              <div className="tl-current"><span>Já aplicada em {done.length} de {here.length}</span></div>
              <p className="v-done">
                {(allDone ? done : done.slice(0, DONE_SHOWN)).map((b) => <Link key={b.target.id} to={`/databases/${b.target.id}`}>{b.target.client}</Link>)}
                {!allDone && done.length > DONE_SHOWN && <button type="button" className="linklike" onClick={() => setAllDone(true)}>e mais {done.length - DONE_SHOWN}</button>}
              </p>
            </>}
          </>}
        </section>

        <aside className="actions">
          <section className="panel" aria-label="O que tem nela">
            <p className="eyebrow">O que tem nela</p>
            <span>Vale para {describeScope(group.items[0].scope)}.</span>
            {release && <span className="muted small">Aprovada por {release.created_by ?? "hub"} em {when(release.created_at)}</span>}
            <ul className="v-reqs">
              {group.items.map((r) => <li key={r.migration_id}><Link className="clamp" title={r.title} to={`/requests/${r.request_id}`}>#{r.request_id} {r.title}</Link></li>)}
            </ul>
            {reverts && <span>Desfaz a versão <Link className="mono" to={`/versions/${encodeURIComponent(reverts)}`}>{reverts}</Link>.</span>}
            {message && <div className="alert bad" role="alert">{message}</div>}
            {revertedBy ? <span>Desfeita pela <Link className="mono" to={`/versions/${encodeURIComponent(revertedBy)}`}>{revertedBy}</Link>.</span>
              : revertRequest ? <Link to={`/requests/${revertRequest.request_id}`}>Reversão em andamento: #{revertRequest.request_id}</Link>
              : me?.role === "dba" && (confirm ? (
                <div className="stack" style={{ gap: 8 }}>
                  <span className="small">Criar a requisição que desfaz a {label}? Ela passa pelo check e pela aprovação.</span>
                  <div className="row"><button type="button" className="outline" onClick={revert}>Criar</button>
                    <button type="button" onClick={() => setConfirm(false)}>Cancelar</button></div>
                </div>
              ) : <button type="button" onClick={() => setConfirm(true)}>Reverter…</button>)}
          </section>
        </aside>
      </div>
    </>
  );
}

function EnvCard({ env, banks, on, onPick }: { env: string; banks: Bank[]; on: boolean; onPick: () => void }) {
  const applied = banks.filter((b) => b.state === "applied").length;
  const failed = banks.some((b) => b.state === "failed");
  return (
    <button type="button" aria-pressed={on} onClick={onPick}>
      <span className="muted small">{env}</span>
      <strong className={applied === banks.length ? "ok" : failed ? "bad" : ""}>{banks.length === 1 ? STATE[banks[0].state].label : `${applied} de ${banks.length}`}</strong>
    </button>
  );
}

/** "espera dev" no cartão; o motivo inteiro ("espera dev: falta em flamengo/dev") no hover. */
function BankCard({ bank: { target: t, state, reason }, label }: { bank: Bank; label: string }) {
  return (
    <li>
      <Link to={deployLink(t.id, label)} aria-label={`Abrir o deploy da ${label} em ${t.client}/${t.environment}`} title={reason ?? undefined}>
        <span><span>{t.client}</span><span className={`small v-state ${STATE[state].cls}`}>{reason?.split(":")[0] ?? STATE[state].label}</span></span>
        <Icon name="right" size={16} />
      </Link>
    </li>
  );
}
