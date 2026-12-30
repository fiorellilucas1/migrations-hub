import { useEffect, useMemo, useRef, useState, type CSSProperties } from "react";
import { Link, useLocation, useNavigate, useParams } from "react-router-dom";
import { usePageTitle } from "../title";
import type { ScopeSchema } from "../types";
import { Icon } from "../components/Icon";
import { Info } from "./Info";
import { layoutCloud, type Cloud } from "./cloud";
import { schemaColors } from "./colors";
import { Download } from "./Download";
import { Filters } from "./Filters";
import { buildModel, byDegree, KINDS, mainSchemas, nameOf, schemaOf, tablesByKind, type Kind, type Match, type SchemaData } from "./model";
import { Schemas } from "./Schemas";
import { Search } from "./Search";
import { Stage, type View } from "./stage";
import { Tip } from "./Tip";

const WHOLE = "inteiro", DETAILS = "hub.diagramas.detalhes";
const HINT: Record<View, string> = {
  overview: "Passe o mouse para achar as tabelas: quanto maior o ponto, mais ligações. Clique num schema para aproximar ou numa tabela para abrir. As sem nenhuma ligação ficam em volta do schema delas. Os pontinhos apagados são só desenho.",
  points: "Passe o mouse num ponto para ver com quem a tabela se liga. Clique para abrir.",
  map: "Cada bloco junta uma tabela central e as ligadas a ela. Clique numa tabela para ver todas as ligações; no → para ir até a outra.",
  focus: "A seta sai da coluna FK e chega na coluna referenciada. Clique numa tabela para colocá-la no centro.",
};
const TIPS = {
  1: "Só as tabelas ligadas direto a esta por FK.",
  2: "As ligadas direto e também as ligadas a elas. Ajuda a ver o caminho entre tabelas, mas enche mais a tela.",
};

/**
 * O diagrama de um escopo. O endereço diz a tela: `/diagramas/<escopo>` (o mapa de pontos), `/<schema>` (o mesmo mapa, perto
 * do schema), `/<schema>/inteiro` (os cartões dele) e `/<schema.tabela>` (a tabela no centro). Dá para mandar o link de qualquer uma.
 */
export function Diagram({ scope, data, source }: { scope: string; data: SchemaData; source: ScopeSchema }) {
  const { target, mode } = useParams(), navigate = useNavigate(), location = useLocation();
  const [ownOnly, setOwnOnly] = useState(false);
  const [outside, setOutside] = useState(false);
  const [levels, setLevels] = useState(1);
  const [expanded, setExpanded] = useState<string | null>(null);   // a tabela em foco com todas as colunas à mostra
  const [selected, setSelected] = useState<string | null>(null);
  const [hide, setHide] = useState<Kind[]>([]);
  const [folded, setFolded] = useState(() => { try { return localStorage.getItem(DETAILS) !== "1"; } catch { return true; } });
  const [zoom, setZoom] = useState(100);
  const [exportError, setExportError] = useState(false);

  const colors = useMemo(() => schemaColors(data), [data]);
  const kinds = useMemo(() => tablesByKind(data), [data]);
  const hidden = useMemo(() => new Set(hide.flatMap((k) => [...kinds.get(k)!])), [kinds, hide]);
  const model = useMemo(() => buildModel(data, { ownOnly, hidden }), [data, ownOnly, hidden]);
  // O lugar dos pontos é calculado uma vez só, com tudo: esconder tabelas não embaralha o mapa.
  const cloud = useMemo(() => { let c: Cloud | null = null; return () => (c ??= layoutCloud(buildModel(data, { ownOnly }), mainSchemas(data))); }, [data, ownOnly]);
  const table = target && model.tables.has(target) ? target : null;
  const schema = table ? schemaOf(table) : target && model.bySchema.has(target) ? target : null;
  const view: View = table ? "focus" : schema ? (mode === WHOLE ? "map" : "points") : "overview";
  const dots = view === "overview" || view === "points";
  usePageTitle(`${table ?? schema ?? "Diagrama"} · ${scope}`);

  const path = (to?: string, m?: string) => `/diagramas/${encodeURIComponent(scope)}${to ? `/${encodeURIComponent(to)}` : ""}${m ? `/${m}` : ""}`;
  const svg = useRef<SVGSVGElement>(null), stage = useRef<Stage | null>(null);
  const pending = useRef<Match | null>(null);           // para onde voar quando a próxima tela abrir
  const matches = useRef<Set<string>>(new Set());
  const open = useRef((_: string) => {});
  open.current = (to) => navigate(path(to));
  const focused = useRef(table);
  focused.current = table;

  useEffect(() => {
    const s = new Stage(svg.current!, { open: (to) => open.current(to), select: setSelected, expand: () => setExpanded(focused.current), zoom: setZoom });
    stage.current = s;
    return () => s.destroy();
  }, []);
  useEffect(() => {
    const s = stage.current!;
    if (view === "map") s.showMap(model, colors, schema!, outside);
    else {
      setSelected(null);
      if (view === "focus") s.showFocus(model, colors, table!, { levels, full: expanded === table });
      else s.showPoints(model, colors, cloud, schema);
    }
    s.mark(matches.current);
    const next = pending.current;
    pending.current = null;
    if (next) s.goTo(next.id, next.column);
  }, [model, colors, cloud, view, table, schema, outside, levels, expanded]);

  /** Vai até um resultado da busca. No foco e no mapa de pontos, a tabela abre no centro; no schema inteiro a câmera voa até ela. */
  function go(m: Match): boolean {
    const s = stage.current!;
    if (view === "focus" || (dots && !m.column)) { navigate(path(m.id)); return true; }
    if (!s.goTo(m.id, m.column)) { pending.current = m; navigate(path(schemaOf(m.id), WHOLE)); }
    return false;
  }
  function pick(id: string): boolean {
    return stage.current!.free && stage.current!.goTo(id);
  }
  /** Trocar de modo mantém a tabela que a pessoa está olhando. */
  const current = () => selected ?? table ?? [...(model.bySchema.get(schema!) ?? [])].sort(byDegree(model))[0];
  function toMap() { const id = current(); pending.current = { id }; navigate(path(schemaOf(id), WHOLE)); }
  /** A tela anterior. Quem abriu o hub direto neste endereço não tem uma: sobe um nível. */
  const back = () => (location.key === "default" || location.state?.first
    ? navigate(table ? path(schema!) : target ? path() : "/diagramas", { replace: true, state: { first: true } }) : navigate(-1));
  /** O planeta inteiro. Se já está nele, só volta ao enquadramento do começo. */
  const home = () => (target ? navigate(path()) : stage.current!.fit(true));
  function fold() {
    setFolded(!folded);
    try { localStorage.setItem(DETAILS, folded ? "1" : "0"); } catch { /* navegador sem armazenamento: vale só nesta visita */ }
  }
  function onlyOwn(on: boolean) {
    setOwnOnly(on);
    if (on && schema && !data.tables.some((t) => t.own && t.schema === schema)) navigate(path());
  }

  async function download(kind: "svg" | "png") {
    setExportError(false);
    try {
      const shot = stage.current!.snapshot();
      if (!shot) return;
      const blob = kind === "svg" ? new Blob([shot.text], { type: "image/svg+xml" }) : await toPng(shot);
      const a = document.createElement("a");
      a.href = URL.createObjectURL(blob);
      a.download = `${scope}-${table ?? schema ?? "visao-geral"}.${kind}`;
      a.click();
      setTimeout(() => URL.revokeObjectURL(a.href), 5000);
    } catch { setExportError(true); }
  }

  // O endereço aponta para uma tabela (ou um schema inteiro) que os filtros esconderam: quais deles.
  const asked = target && !schema ? data.tables.filter((t) => t.id === target || t.schema === target).map((t) => t.id) : [];
  const hiding = KINDS.map(({ kind }) => kind).filter((k) => hide.includes(k) && asked.some((id) => kinds.get(k)!.has(id)));
  const hasOwn = data.tables.some((t) => t.own);
  const tables = [...model.bySchema.values()].reduce((n, ids) => n + ids.length, 0);
  return (
    <div className={`dg-page${dots ? " dots" : ""}`}>
      <div className="page-title">
        <div className="page-head">
          <nav className="crumb" aria-label="Onde estou"><Link to="/diagramas">Diagramas</Link>
            {schema && <>{" / "}<Link to={path()}>{scope}</Link></>}{table && <>{" / "}<Link to={path(schema!)}>{schema}</Link></>}</nav>
          <h1>{table ? nameOf(table) : schema ?? scope}</h1>
        </div>
        <Search model={model} colors={colors} schema={schema} live={view === "map"} canFly={(id) => stage.current!.has(id)} go={go} openSchema={(s) => navigate(path(s))}
          onMatches={(ids) => { matches.current = ids; stage.current?.mark(ids); }} onClear={() => stage.current?.select(null)} />
      </div>
      {source.baseline.startsWith("padrão") && <div className="alert warn">Este escopo ainda não tem v0 cadastrada: o diagrama parte da base padrão dos checks, não do banco dele.</div>}
      {target && !schema && (hiding.length
        ? <div className="alert warn">{target} está escondida pelos filtros. <button type="button" className="linklike" onClick={() => setHide(hide.filter((k) => !hiding.includes(k)))}>Mostrar</button></div>
        : <div className="alert warn">Não encontrei {target} em {scope}. Busque pelo nome da tabela.</div>)}
      {exportError && <div className="alert bad">Não consegui gerar o arquivo. Tente em SVG.</div>}
      <section className="panel list dg">
        <div className="list-bar">
          <div className="dg-nav" role="group" aria-label="Navegação">
            <button type="button" onClick={back}><Icon name="back" size={16} />Voltar</button>
            <button type="button" title={`Todos os schemas de ${scope}`} onClick={home}><Icon name="home" size={16} />Início</button>
          </div>
          {schema && (
            <div className="pills" role="group" aria-label="Modo de visualização">
              <button type="button" aria-pressed={dots} onClick={() => !dots && navigate(path(schemaOf(current())))}>Mapa de pontos</button>
              <button type="button" aria-pressed={view === "focus"} onClick={() => view !== "focus" && navigate(path(current()))}>Foco na tabela</button>
              <button type="button" aria-pressed={view === "map"} onClick={() => view !== "map" && toMap()}>Schema inteiro</button>
            </div>
          )}
          {view === "focus" && (
            <div className="pills" role="group" aria-label="Níveis de ligação">
              {([1, 2] as const).map((n) => <Tip key={n} text={TIPS[n]}><button type="button" aria-pressed={levels === n} onClick={() => setLevels(n)}>{n === 1 ? "1 nível" : "2 níveis"}</button></Tip>)}
            </div>
          )}
          <Filters kinds={kinds} hidden={hide} change={setHide} />
          {view === "map" && <label className="inline"><input type="checkbox" checked={outside} onChange={(e) => setOutside(e.target.checked)} /> Ligadas de outros schemas</label>}
          {hasOwn && (view === "map" || dots) && <label className="inline"><input type="checkbox" checked={ownOnly} onChange={(e) => onlyOwn(e.target.checked)} /> Só as exclusivas do cliente</label>}
          <div className="dg-tools">
            <button type="button" aria-label="Diminuir zoom" onClick={() => stage.current!.zoomBy(1.25)}>−</button>
            <span className="muted small">{zoom}%</span>
            <button type="button" aria-label="Aumentar zoom" onClick={() => stage.current!.zoomBy(0.8)}>+</button>
            <button type="button" onClick={() => stage.current!.fit(true)}>Ver tudo</button>
            <Download save={download} />
          </div>
        </div>
        <div className={`dg-body${dots ? " wide" : folded ? " folded" : ""}`}>
          <div className="dg-stage" style={{ "--c": schema ? colors.get(schema) : undefined } as CSSProperties}>
            <svg ref={svg} role="group" aria-label={`Diagrama de ${table ?? schema ?? scope}`} />
            {!model.bySchema.size && <p className="muted dg-empty">Nenhuma tabela com os filtros atuais.</p>}
            {view === "overview" && !!model.bySchema.size && <p className="dg-totals"><span>tabelas: {tables}</span><span>schemas: {model.bySchema.size}</span></p>}
            {!dots && <p className="muted small dg-hint">{HINT[view]}</p>}
          </div>
          {dots ? <Schemas model={model} source={source} colors={colors} schema={schema} hint={HINT[view]} path={path} light={(s) => stage.current?.light(s)} />
            : <div className="dg-side">
                <button type="button" className="dg-fold" aria-expanded={!folded} aria-label={folded ? "Mostrar detalhes" : "Recolher detalhes"} title={folded ? "Mostrar detalhes" : "Recolher detalhes"} onClick={fold}><Icon name="right" size={16} className={folded ? "flip" : undefined} />{folded && <span>Detalhes</span>}</button>
                {!folded && <Info key={`${view}|${selected ?? target}`} model={model} view={view} table={view === "focus" ? table : selected} schema={schema} levels={levels} path={path} pick={pick} />}
              </div>}
        </div>
      </section>
    </div>
  );
}

async function toPng({ text, w, h }: { text: string; w: number; h: number }): Promise<Blob> {
  const img = new Image();
  img.src = `data:image/svg+xml;charset=utf-8,${encodeURIComponent(text)}`;
  await img.decode();
  // O navegador tem um limite de tamanho para a imagem: um schema enorme sai com menos resolução.
  const k = Math.min(2, 16000 / w, 16000 / h, Math.sqrt(1.2e8 / (w * h))), canvas = document.createElement("canvas");
  canvas.width = Math.floor(w * k); canvas.height = Math.floor(h * k);
  canvas.getContext("2d")!.drawImage(img, 0, 0, canvas.width, canvas.height);
  return new Promise((ok, fail) => canvas.toBlob((b) => (b ? ok(b) : fail(new Error("png"))), "image/png"));
}
