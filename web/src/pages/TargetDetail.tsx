import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { SkeletonRows } from "../components/Skeleton";
import { Link, useLocation, useNavigate, useParams, useSearchParams } from "react-router-dom";
import { api } from "../api";
import { ChoicePills } from "../components/ChoicePills";
import { DeployBar } from "../components/DeployBar";
import { fmtTime } from "../components/CheckRunView";
import { DriftBadge, DriftPanel } from "../components/DriftPanel";
import { HoldButton } from "../components/HoldButton";
import { ShowMore, useShowMore } from "../components/Pager";
import { StatusBadge } from "../components/StatusBadge";
import { useSession } from "../session";
import { usePageTitle } from "../title";
import { clientCap, linesOf, pairOf, planOf, type Line, type Pair, type Row, type Version } from "../lines";
import { ENVS } from "../rollout";
import { fitFont } from "../fit";
import type { Deployment, DeployProgress, DriftCheck, TargetDatabase } from "../types";

const POLL_MS = 2000;
/** Quantas versões já aplicadas aparecem em cada linha antes do "Mostrar mais". */
const STEP = 6;
/** O último banco aberto: o Deploy do menu volta nele. */
const LAST = "hub.deploy.target";
const busy = (p: DeployProgress | null) => p?.status === "queued" || p?.status === "running";

/**
 * Um banco de destino e as duas linhas dele, whitelabel e cliente. Clicar numa versão diz até onde a linha deve ir:
 * acima da atual aplica, abaixo desfaz. O cartão ao lado mostra o par de destino, o que vai rodar, na ordem, e o que
 * merece atenção antes de confirmar.
 */
export function TargetDetail() {
  const id = Number(useParams().id);
  useEffect(() => { localStorage.setItem(LAST, String(id)); }, [id]);
  return <Target id={id} />;
}

/** Deploy, no menu: abre o último banco aberto ou, na primeira vez, o primeiro com versão faltando. */
export function OpenDeploy() {
  const navigate = useNavigate();
  const [error, setError] = useState<string | null>(null);
  const [none, setNone] = useState(false);
  useEffect(() => {
    api.listTargets().then(({ items }) => {
      const last = Number(localStorage.getItem(LAST));
      const t = items.find((x) => x.id === last) ?? items.find((x) => x.pending_count) ?? items[0];
      if (t) navigate(`/databases/${t.id}`, { replace: true }); else setNone(true);
    }).catch((e) => setError(e.message));
  }, [navigate]);
  if (error) return <div className="alert bad">{error}</div>;
  return none ? <p className="muted">Nenhum banco de destino cadastrado. O gestor cadastra em Gestão → Escopos.</p> : <p className="muted">Carregando…</p>;
}

function Target({ id }: { id: number }) {
  const [params] = useSearchParams();
  const wanted = params.get("to");   // a versão que veio no link (da página da versão)
  const navigate = useNavigate();
  const { me } = useSession();
  const [target, setTarget] = useState<TargetDatabase | null>(null);
  const [targets, setTargets] = useState<TargetDatabase[]>([]);
  const [versions, setVersions] = useState<Row[]>([]);
  const [history, setHistory] = useState<Deployment[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [picked, setPicked] = useState<Pair | null>(null);
  const [note, setNote] = useState<string | null>(null);   // o que mudou na outra linha por causa do clique
  // O andamento vem somado da API: o histórico é paginado e, num deploy grande, não traz a que está rodando.
  const [progress, setProgress] = useState<DeployProgress | null>(null);
  const [watched, setWatched] = useState(false);  // o deploy andou nesta tela: aí mostra também o fim dele
  const [message, setMessage] = useState<string | null>(null);
  const [override, setOverride] = useState("");
  const [drift, setDrift] = useState<DriftCheck | null>(null);
  const [tab, setTab] = useState<"versions" | "drift">(window.location.hash === "#drift" ? "drift" : "versions");
  const location = useLocation();
  useEffect(() => { setTab(window.location.hash === "#drift" ? "drift" : "versions"); }, [location]);
  function pickTab(t: "versions" | "drift") {
    setTab(t);
    window.history.replaceState(null, "", t === "drift" ? "#drift" : window.location.pathname);
  }

  // Trocar de banco não apaga a tela: o banco anterior fica, apagado, até o novo chegar. Resposta de um banco que já
  // não é o da tela é jogada fora. O que foi escolhido num banco não vaza para o outro.
  const showing = useRef(id);
  showing.current = id;
  useEffect(() => { setPicked(null); setNote(null); setMessage(null); setOverride(""); setWatched(false); setDrift(null); }, [id]);
  const [tries, setTries] = useState(0);  // muda a cada resposta: uma falha passageira não para a atualização sozinha
  const load = useCallback(() =>
    Promise.all([api.listTargets(), api.appliedMigrations(id), api.pendingVersions(id), api.listDeployments(id), api.deployProgress(id)])
      .then(([t, a, p, h, d]) => {
        if (showing.current !== id) return;
        const found = t.items.find((x) => x.id === id);
        if (!found) throw new Error(`Banco de destino ${id} não encontrado.`);
        setError(null); setTarget(found); setTargets(t.items); setHistory(h.items); setProgress(d.progress);
        setVersions([...a.items.map((v) => ({ ...v, applied: true })), ...p.items.map((v) => ({ ...v, applied: false }))]);
        if (busy(d.progress)) setWatched(true);
      })
      .catch((e) => { if (showing.current === id) setError(e.message); }).finally(() => setTries((n) => n + 1)), [id]);
  usePageTitle(target ? `${target.client}/${target.environment}` : null);

  useEffect(() => { load(); }, [load]);
  useEffect(() => {
    if (!busy(progress)) return;
    const t = setTimeout(load, POLL_MS);
    return () => clearTimeout(t);
  }, [progress, load, tries]);

  const lines = useMemo(() => linesOf(versions, target?.client ?? ""), [versions, target]);
  if (error && !target) return <div className="alert bad">{error}</div>;
  if (!target) return <section className="panel list"><SkeletonRows rows={5} /></section>;
  const stale = target.id !== id;
  const isDba = me?.role === "dba";
  const canDeploy = !!me?.[`can_deploy_${target.environment}`];
  const running = busy(progress);

  const now: Pair = pairOf(lines);
  const newest: Pair = { whitelabel: lines[0].versions[0]?.number ?? 0, client: lines[1].versions[0]?.number ?? 0 };
  // Sem escolha: a versão do link; senão, subir tudo. Durante um deploy, a tela acompanha o banco.
  const asked = wanted ? lines.flatMap((l) => l.versions).find((v) => v.release_label === wanted) : undefined;
  const initial: Pair = !canDeploy || running ? now : asked && !asked.applied ? reach(now, asked) : newest;
  const goal = picked ?? initial;
  const plan = planOf(lines, goal);
  const early = plan.add.filter((v) => v.blocked_reason);
  const any = plan.undo.length + plan.add.length > 0;
  const dest = `${goal.whitelabel}.${goal.client}`;

  function reach(from: Pair, v: Version): Pair {
    if (v.line === "whitelabel") return { ...from, whitelabel: Math.max(from.whitelabel, v.number) };
    return { whitelabel: Math.max(from.whitelabel, v.min_whitelabel ?? 0), client: Math.max(from.client, v.number) };
  }
  function pick(line: Line, n: number) {
    setMessage(null); setWatched(false);
    if (line.key === "whitelabel") {
      const cap = clientCap(lines[1], goal.client, n);
      setNote(cap < goal.client ? `A ${target!.client} ${goal.client} precisa de uma WL maior que a ${n}, então a linha do cliente foi para a ${cap}.` : null);
      setPicked({ whitelabel: n, client: cap });
    } else {
      const min = line.versions.find((v) => v.number === n)?.min_whitelabel ?? 0;
      setNote(min > goal.whitelabel ? `A ${target!.client} ${n} precisa da WL ${min}, então a WL foi junto.` : null);
      setPicked({ whitelabel: Math.max(goal.whitelabel, min), client: n });
    }
  }
  async function move() {
    setMessage(null);
    try {
      await api.moveTarget(target!.id, goal, early.length ? override.trim() : undefined);
      setPicked(null); setNote(null); setOverride(""); await load();
    } catch (e) { setMessage((e as Error).message); }
  }

  const clients = [...new Set(targets.map((t) => t.client))];
  const envs = ENVS.filter((e) => targets.some((t) => t.client === target.client && t.environment === e));
  const open = (client: string, env: string) => {
    const of = targets.filter((t) => t.client === client);
    navigate(`/databases/${(of.find((t) => t.environment === env) ?? of[0]).id}${tab === "drift" ? "#drift" : ""}`);
  };
  const label = plan.undo.length && plan.add.length ? `Segure para mover para ${dest}` : plan.undo.length ? `Segure para desfazer até ${dest}` : `Segure para aplicar até ${dest}`;

  return (
    <>
      <div className="page-head">
        <span className="crumb"><Link to={`/versions?client=${encodeURIComponent(target.client)}`}>Versões</Link> / {target.client} / {target.environment}</span>
        <h1>{target.client}/{target.environment}</h1>
        {targets.length > 1 && <div className="v-filters">
          <ChoicePills list label="Cliente" options={clients} value={target.client} onPick={(c) => open(c, target.environment)} />
          <ChoicePills label="Ambiente" options={envs} value={target.environment} onPick={(e) => open(target.client, e)} />
        </div>}
      </div>

      <div className="page-tabs" role="tablist" aria-label="Banco">
        <button type="button" role="tab" aria-selected={tab === "versions"} onClick={() => pickTab("versions")}>Versões</button>
        <button type="button" role="tab" aria-selected={tab === "drift"} onClick={() => pickTab("drift")}>
          Drift <DriftBadge color={drift ? drift.color ?? target.drift_color : target.drift_color}
            status={drift ? drift.status : target.drift_status} />
        </button>
      </div>

      <div className={`swap${stale ? " stale" : ""}${picked ? " live" : ""}`} aria-busy={stale}>
      {tab === "drift" ? <DriftPanel key={target.id} targetId={target.id} canRequest={canDeploy || !!me?.can_approve} onLatest={setDrift} /> : (
      <div className="timeline-layout">
        <section className="panel" aria-label="Versões">
          <div><h2 style={{ margin: 0 }}>{canDeploy ? "Em que versão este banco deve ficar" : "Versões deste banco"}</h2>
            {canDeploy && <span className="muted small">Clique numa versão de cada linha. Acima da atual, aplica; abaixo, desfaz.</span>}</div>
          {progress && (running || progress.status === "failed" || watched) && <DeployBar progress={progress} />}
          {error && <div className="alert warn" role="status">Não deu para atualizar: {error}{running ? " Tentando de novo…" : ""}</div>}
          <div className="lanes">
            {lines.map((l) => <Lane key={l.key} line={l} goal={goal[l.key]} onPick={canDeploy && !running ? (n) => pick(l, n) : null} />)}
          </div>
          <details>
            <summary><strong>Histórico de deploys</strong> <span className="muted">({history.length})</span></summary>
            <div className="stack" style={{ paddingTop: 8 }}>
              {!history.length && <p className="muted">Nenhum deploy ainda.</p>}
              {history.map((d) => <DeploymentView key={d.id} d={d} />)}
            </div>
          </details>
        </section>

        {canDeploy && <aside className="actions">
          <section className="panel deploy-card" aria-label="O que vai rodar">
            <h2 style={{ margin: 0 }}>O que vai rodar</h2>
            <div className="from-to mono" style={{ fontSize: fitFont(`${target.current_release ?? "nenhuma"} → ${any ? dest : ""}`, 300, 28, 16) }}><span>{target.current_release ?? "nenhuma"}</span>
              {any && <><span aria-hidden="true">→</span><strong key={dest} className="bump">{dest}</strong></>}</div>
            {message && <div className="alert bad" role="alert">{message}</div>}
            {!any && <span className="muted">{running ? "Esperando o deploy terminar." : "O banco já está nesta versão. Escolha outra para aplicar ou desfazer."}</span>}
            {any && <>
              <ol className="plan">
                {[...plan.undo, ...plan.add].map((v) => (
                  <li key={v.migration_id}><span className={`lane-state ${v.applied ? "down" : "up"}`}>{v.applied ? "Desfazer" : "Aplicar"}</span>
                    <strong className="mono">{v.release_label}</strong>
                    <Link className="small" to={`/requests/${v.request_id}`} title="Abrir a requisição, com o SQL">#{v.request_id} {v.title}</Link></li>
                ))}
              </ol>
              {note && <div className="alert warn small" role="status">{note}</div>}
              {plan.skipped && <div className="alert warn small"><strong>Fora da ordem de aprovação.</strong> {plan.skipped}</div>}
              {plan.undo.length > 0 && <div className="alert bad small"><strong>Desfazer pode apagar dados</strong> das tabelas e colunas que essas
                versões criaram. Elas voltam a ficar pendentes só neste banco. Para tirar uma mudança de vez, abra a versão e use "Reverter…".</div>}
              {early.length > 0 && <div className="stack" style={{ gap: 8 }} aria-label="Fora da ordem">
                <div className="alert warn small">Fora da ordem de promoção: {early.map((v) => <div key={v.migration_id}>{v.release_label}: {v.blocked_reason}</div>)}</div>
                {isDba ? <label className="small">Motivo para furar a ordem (fica no deploy)
                  <textarea aria-label="Motivo para furar a ordem" value={override} onChange={(e) => setOverride(e.target.value)} rows={2} /></label>
                  : <span className="muted small">Só um DBA pode furar a ordem.</span>}
              </div>}
              <HoldButton label={label} tone={plan.undo.length || early.length ? "danger" : "primary"}
                disabled={running || (early.length > 0 && (!isDba || !override.trim()))} onConfirm={move} />
            </>}
          </section>
        </aside>}
      </div>
      )}
      </div>
    </>
  );
}

const STATE = { kept: "aplicada", up: "vai aplicar", down: "vai desfazer", off: "pendente" };

/** Uma linha do banco, da versão mais nova para a mais antiga. `onPick` nulo: só leitura. */
function Lane({ line, goal, onPick }: { line: Line; goal: number; onPick: ((n: number) => void) | null }) {
  const ahead = line.versions.filter((v) => !v.applied).length;
  const list = useShowMore(line.versions, Math.max(STEP, ahead + 4));
  return (
    <div className="lane" role="group" aria-label={`Linha ${line.name}`}>
      <strong>{line.name}</strong>
      {!line.versions.length && <span className="muted">{line.key === "client" ? "Este cliente não tem versões próprias." : "Nenhuma versão whitelabel ainda."}</span>}
      {list.shown.map((v) => {
        const want = v.number <= goal, state = v.applied ? (want ? "kept" : "down") : want ? "up" : "off";
        const done = v.reverted_by_release ? ` · revertida pela ${v.reverted_by_release}` : v.release_revert_request_id ? ` · reversão #${v.release_revert_request_id} em andamento` : "";
        const body = <>
          <span className="lane-top"><strong className="mono">{v.release_label}</strong><span className={`lane-state ${state}`}>{STATE[state]}</span></span>
          <span>{v.title}</span>
          <span className="muted small">requisição #{v.request_id}{v.min_whitelabel ? ` · precisa da WL ${v.min_whitelabel}` : ""}{done}</span></>;
        return onPick ? <button key={v.migration_id} type="button" className="lane-card" aria-pressed={v.number === goal} onClick={() => onPick(v.number)}>{body}</button>
          : <div key={v.migration_id} className="lane-card">{body}</div>;
      })}
      <ShowMore hidden={list.hidden} step={STEP} what="versões" onClick={list.more} />
      {onPick && !list.hidden && line.versions.length > 0 && (
        <button type="button" className="lane-card zero" aria-pressed={goal === 0} onClick={() => onPick(0)}>Nenhuma versão desta linha</button>
      )}
    </div>
  );
}

function DeploymentView({ d }: { d: Deployment }) {
  return (
    <details className="stack">
      <summary className="row">
        <strong>#{d.id}</strong>
        <span className="badge">{d.kind === "rollback" ? "rollback" : "aplicar"}</span>
        <span>versão {d.release_label ?? "sem versão"}</span>
        <StatusBadge status={d.status} />
        <span className="muted small">por {d.executed_by.github_login} · {fmtTime(d.finished_at ?? d.started_at ?? d.created_at)}</span>
        {d.override_reason && <span className="badge warn" title={d.override_reason}>fora da ordem</span>}
      </summary>
      {d.override_reason && <div className="alert warn small" style={{ marginTop: 6 }}>Fora da ordem de promoção. Motivo: {d.override_reason}</div>}
      <pre style={{ marginTop: 6, whiteSpace: "pre-wrap" }}>{d.log ?? "Sem log ainda."}</pre>
    </details>
  );
}
