import { boundsOf, freeCard, freeCurve, HEAD, layoutFocus, layoutMap, ROW, rowY, type Arrow, type Box, type Card, type Point } from "./layout";
import type { Cloud } from "./cloud";
import { plural, schemaOf, type Model, type Relation } from "./model";
import { Points } from "./points";

/**
 * O palco do diagrama: desenha no <svg> e cuida de zoom, arrasto, câmera e realce. É feito direto no DOM porque são
 * centenas de tabelas se mexendo a cada quadro; a página (React) cuida do resto e recebe o que aconteceu por `StageEvents`.
 */
/** `overview` e `points` são o mesmo mapa de pontos: inteiro ou com a câmera num schema. */
export type View = "overview" | "points" | "map" | "focus";
export type StageEvents = {
  /** Clicaram numa tabela (ou num schema, no mapa de pontos) que abre outra tela. */
  open: (target: string) => void;
  select: (id: string | null) => void;
  expand: () => void;
  zoom: (percent: number) => void;
};

/** `points`: o caminho arrumado pelo layout. Sem ele (a ligação é entre dois blocos, ou a pessoa arrastou o cartão), a seta é uma curva. */
type LiveArrow = { relation: Relation; el: Element; points?: Point[] };
type Live = { root: Element; selected: string | null; foundIn: string | null; cards: Map<string, { card: Card; el: Element; arrows: LiveArrow[] }>; arrows: LiveArrow[] };

const esc = (v: string) => v.replace(/[&<>"']/g, (c) => `&#${c.charCodeAt(0)};`);
/** Abaixo deste zoom o nome da tabela aparece em letra maior. */
const FAR = 0.45;
/** O foco não abre com menos zoom que isto: as colunas têm que dar para ler. */
const READABLE = 0.5;
const DRAG = 5;
const EXPORTED = ["fill", "fill-opacity", "stroke", "stroke-opacity", "stroke-width", "stroke-dasharray", "stroke-linejoin", "paint-order",
  "opacity", "r", "font-family", "font-size", "font-weight", "text-anchor", "display"];

export class Stage {
  view: View = "overview";
  private m!: Model;
  private colors = new Map<string, string>();
  private home = "";
  private live: Live | null = null;
  private points: Points | null = null;
  private picked: string | null = null;    // o schema aberto no mapa de pontos
  private box: Box | null = null;
  private center: { x: number; y: number; h: number } | null = null;
  private vb = { x: 0, y: 0, w: 1000, h: 700 };
  private flight = 0;
  private settle = 0;
  private moved = false;                   // a pessoa mexeu na câmera desde o último enquadramento
  private highlight: (el: Element | null) => void = () => {};
  private readonly calm = window.matchMedia?.("(prefers-reduced-motion: reduce)").matches ?? false;
  private readonly off = new AbortController();
  private resize: ResizeObserver | null = null;

  constructor(private readonly svg: SVGSVGElement, private readonly on: StageEvents) {
    this.listen();
    if (typeof ResizeObserver !== "undefined") {
      let width = svg.clientWidth;
      this.resize = new ResizeObserver(() => {
        // Recolher o painel muda a largura: quem já mexeu na câmera continua vendo a mesma coisa, no mesmo zoom.
        if (svg.clientWidth === width) return this.apply();
        const k = width / this.vb.w || 1;
        width = svg.clientWidth;
        if (!this.moved || !width) return this.fit();
        this.vb.w = width / k; this.vb.h = svg.clientHeight / k;
        this.apply();
      });
      this.resize.observe(svg);
    }
  }

  destroy() {
    this.off.abort();
    this.resize?.disconnect();
    cancelAnimationFrame(this.flight);
    clearTimeout(this.settle);
    this.svg.replaceChildren();
  }

  private get ratio() { const r = this.svg.clientWidth / Math.max(this.svg.clientHeight, 1); return r || 1.6; }
  private reset(view: View, m: Model, colors: Map<string, string>, schema: string) {
    cancelAnimationFrame(this.flight); clearTimeout(this.settle);
    Object.assign(this, { view, m, colors, home: schema, points: null, picked: null, live: null, center: null, box: null, highlight: () => {} });
  }

  // --- cartões e setas -------------------------------------------------------

  private cardSvg(c: Card): string {
    const focus = c.role === "focus", free = c.role === "free", right = 12;
    const top = `M0 8a8 8 0 0 1 8 -8H${c.w - 8}a8 8 0 0 1 8 8V`;
    const rows = c.rows.map((r, i) => {
      const y = HEAD + i * ROW;
      return `${r.linked || r.self || r.found ? `<rect class="dg-hit${r.found ? " found" : ""}" x="1" y="${y}" width="${c.w - 2}" height="${ROW}"/>` : ""}`
        + `<text class="soft" x="12" y="${y + 15.5}" font-size="10.5" font-weight="700">${r.key}</text>`
        + `<text x="${12 + c.keyWidth}" y="${y + 15.5}" font-size="12"${r.key.startsWith("PK") ? ' font-weight="700"' : ""}>${esc(r.name)}${r.self ? " ↺" : ""}</text>`
        + `<text class="${r.to ? "dg-go" : "soft"}"${r.to ? ` data-go="${esc(r.to)}"` : ""} x="${c.w - 12}" y="${y + 15.5}" font-size="11" text-anchor="end">${r.to ? `<title>Ir para ${esc(r.to)}</title>` : ""}${esc(r.type)}</text>`;
    }).join("");
    const foot = c.hidden || c.open ? `<text class="soft${focus || free ? " dg-expand" : ""}" x="12" y="${HEAD + c.rows.length * ROW + 15}" font-size="12">`
      + `${c.hidden ? `+ ${plural(c.hidden, "coluna", "colunas")}` : "Mostrar menos"}</text>` : "";
    const schema = c.schema === this.home ? "" : `<circle class="dg-dot" cx="${c.w - right - c.schema.length * 6.6 - 10}" cy="17" r="4"/>`
      + `<text class="mono" x="${c.w - right}" y="21" font-size="11" text-anchor="end">${esc(c.schema)}</text>`;
    const tint = free ? `;--tint:${Math.min(0.62, 0.13 + this.m.degree(c.id) * 0.014).toFixed(2)}` : "";
    return `<g class="dg-card${focus ? " focus" : ""}" style="--c:${this.color(c.schema)}${tint}" data-id="${esc(c.id)}" transform="translate(${c.x},${c.y})"`
      + `${focus ? "" : ` tabindex="0" role="${free ? "button" : "link"}" aria-label="${free ? "Selecionar" : "Colocar em foco"} ${esc(c.id)}"`}>`
      + `<title>${esc(c.id)}</title><rect class="dg-frame" width="${c.w}" height="${c.h}" rx="8"/><path class="dg-head" d="${top}${HEAD}H0Z"/>`
      + `<path class="dg-rule" d="M0 ${HEAD}H${c.w}"/><g class="dg-near"><text x="12" y="22" font-size="13.5" font-weight="600">${esc(c.name)}</text>${schema}</g>${farTitle(c)}`
      + `<g class="mono">${rows}</g>${foot}</g>`;
  }

  private color(schema: string) { return this.colors.get(schema) ?? "#7d879b"; }

  // --- foco ------------------------------------------------------------------

  showFocus(m: Model, colors: Map<string, string>, id: string, { levels, full }: { levels: number; full: boolean }) {
    this.reset("focus", m, colors, schemaOf(id));
    const { cards, arrows, focus } = layoutFocus(m, id, { levels, full, ratio: Math.max(0.7, this.ratio) });
    this.svg.innerHTML = `<g class="dg-focus">${cards.map((c) => this.cardSvg(c)).join("")}<g pointer-events="none">${arrows.map(arrowSvg).join("")}</g></g>`;
    this.box = boundsOf(cards, 40);
    this.center = { x: focus.x + focus.w / 2, y: focus.y, h: focus.h };
    const root = this.svg.firstElementChild!, lines = [...root.querySelectorAll<SVGElement>(".dg-arrow")], els = [...root.querySelectorAll<SVGElement>(".dg-card")];
    this.highlight = (el) => {
      const card = el?.closest<SVGElement>(".dg-card"), at = card && !card.classList.contains("focus") ? card.dataset.id! : null;
      const near = new Set([at, id]);
      root.classList.toggle("lit", !!at);
      for (const line of lines) {
        const on = !!at && (line.dataset.from === at || line.dataset.to === at);
        line.classList.toggle("on", on);
        if (on) near.add(line.dataset.from!).add(line.dataset.to!);
      }
      for (const x of els) x.classList.toggle("on", !!at && near.has(x.dataset.id!));
    };
    this.fit();
  }

  // --- schema inteiro ----------------------------------------------------------

  showMap(m: Model, colors: Map<string, string>, schema: string, outside: boolean) {
    const selected = this.view === "map" ? this.live?.selected : null;
    this.reset("map", m, colors, schema);
    const o = layoutMap(m, schema, { ratio: Math.max(0.5, Math.min(2.6, this.ratio)), outside });
    this.drawFree(o.cards, o.relations, o.arrows, o.loose
      ? `<text class="dg-loose" x="${o.loose.x}" y="${o.loose.y}">Sem ligação neste schema (${o.loose.n.toLocaleString("pt-BR")})</text>` : "");
    this.fit();
    this.select(selected && this.has(selected) ? selected : null);
  }

  private drawFree(cards: Card[], relations: Relation[], arrows: Arrow[], extra = "") {
    const used = relations.filter((r) => r.from !== r.to), paths = new Map(arrows.map((a) => [a.relation, a.points]));
    this.svg.innerHTML = `<g class="dg-free"><g pointer-events="none">${used.map((r) =>
      `<g class="dg-arrow${paths.has(r) ? "" : " apart"}"><path/><path class="tip"/><circle r="3"/></g>`).join("")}</g>${extra}<g>${cards.map((c) => this.cardSvg(c)).join("")}</g></g>`;
    const root = this.svg.firstElementChild!, els = root.lastElementChild!.children, lines = root.firstElementChild!.children;
    const live: Live = { root, selected: null, foundIn: null, arrows: used.map((relation, i) => ({ relation, el: lines[i], points: paths.get(relation) })),
      cards: new Map(cards.map((card, i) => [card.id, { card, el: els[i], arrows: [] }])) };
    this.live = live;
    for (const a of live.arrows) { live.cards.get(a.relation.from)!.arrows.push(a); live.cards.get(a.relation.to)!.arrows.push(a); this.trace(a); }
    this.box = cards.length ? boundsOf(cards, 50) : null;
    this.highlight = (el) => {
      const id = el?.closest<SVGElement>(".dg-card")?.dataset.id ?? live.selected, near = new Set([id]);
      root.classList.toggle("lit", !!id);
      for (const { relation: r, el: line } of live.arrows) {
        const on = !!id && (r.from === id || r.to === id);
        line.classList.toggle("on", on);
        if (on) near.add(r.from).add(r.to);
      }
      for (const [k, x] of live.cards) x.el.classList.toggle("on", !!id && near.has(k));
    };
  }

  private trace({ relation, el, points }: LiveArrow) {
    if (points) { el.innerHTML = arrowPath(points); return; }
    const c = freeCurve(this.live!.cards.get(relation.from)!.card, this.live!.cards.get(relation.to)!.card, relation), [line, tip, dot] = el.children;
    line.setAttribute("d", c.d);
    tip.setAttribute("d", `M${c.x2} ${c.y2}l${c.side * 10} -5v10z`);
    dot.setAttribute("cx", String(c.x1)); dot.setAttribute("cy", String(c.y1));
  }

  /** Troca o cartão no lugar (abrir as colunas, mostrar a coluna achada) sem mexer nos outros. */
  private redraw(id: string, options: { full?: boolean; found?: string } = {}, keepWidth = true) {
    const x = this.live!.cards.get(id)!, next = freeCard(this.m, id, { ...options, away: x.card.away });
    next.x = x.card.x; next.y = x.card.y;
    next.w = Math.max(next.w, keepWidth ? x.card.w : 0);
    x.card = next;
    const classes = x.el.getAttribute("class")!, parent = x.el.parentElement!;
    x.el.remove();
    parent.insertAdjacentHTML("beforeend", this.cardSvg(next));
    x.el = parent.lastElementChild!;
    x.el.setAttribute("class", classes);
    x.arrows.forEach((a) => { this.loosen(a); this.trace(a); });
  }
  /** O cartão mudou de lugar ou de tamanho: o caminho arrumado não serve mais. */
  private loosen(a: LiveArrow) { a.points = undefined; }

  has(id: string) { return !!this.live?.cards.has(id); }
  get free() { return !!this.live; }
  get selected() { return this.live?.selected ?? null; }

  /** A tabela clicada fica acesa com as ligadas a ela. */
  select(id: string | null, column?: string) {
    const live = this.live;
    if (!live) return;
    if (live.foundIn && (live.foundIn !== id || column)) { const old = live.foundIn; live.foundIn = null; if (this.has(old)) this.redraw(old, this.openOption(old)); }
    if (live.selected) live.cards.get(live.selected)?.el.classList.remove("picked");
    live.selected = id;
    if (id) {
      if (column) { live.foundIn = id; this.redraw(id, { ...this.openOption(id), found: column }); }
      const { el } = live.cards.get(id)!;
      el.classList.add("picked");
      el.parentElement!.appendChild(el);   // por cima das outras
    }
    this.highlight(null);
    this.on.select(id);
  }
  private openOption(id: string) { return { full: this.live!.cards.get(id)!.card.open }; }

  /** Leva a câmera até a tabela (e a coluna). Devolve falso se ela não está nesta tela. */
  goTo(id: string, column?: string): boolean {
    if (!this.has(id)) return false;
    this.moved = true;
    this.select(id, column);
    const { card: c } = this.live!.cards.get(id)!, y = column ? rowY(c, column) : c.y + Math.min(c.h, 300) / 2;
    this.fly({ x: c.x, x2: c.x + c.w, y: y - 40, y2: y + 40 }, this.svg.clientWidth < 700 ? 0.75 : 0.95);
    return true;
  }

  /** Marca as tabelas que a busca achou. */
  mark(ids: Set<string>) {
    if (this.points) { this.points.mark(ids); this.repaint(); }
    this.live?.cards.forEach((x, id) => x.el.classList.toggle("match", ids.has(id)));
  }

  // --- mapa de pontos ---------------------------------------------------------

  /** O escopo inteiro, ou com a câmera num schema. Entre um e outro o desenho é o mesmo: só a câmera anda. */
  showPoints(m: Model, colors: Map<string, string>, cloud: () => Cloud, schema: string | null) {
    const same = this.points?.model === m && this.points.colors === colors, view: View = schema ? "points" : "overview";
    if (!same) {
      this.reset(view, m, colors, "");
      this.points = new Points(this.svg, m, colors, cloud());
      this.box = m.bySchema.size ? this.points.box : null;
      this.highlight = (el) => this.light(el?.closest<SVGElement>(".dg-name")?.dataset.schema ?? null);
    }
    this.view = view; this.picked = schema; this.moved = false;
    this.points!.open(schema);
    if (!same || !this.box) return this.fit();
    const { x, y, w, h } = this.frameOf(schema);
    this.fly({ x, y, x2: x + w, y2: y + h }, this.svg.clientWidth / w);
  }

  /** Acende um schema inteiro no mapa de pontos: o nome dele na lista ou no desenho está com o mouse em cima. */
  light(schema: string | null) { if (this.points?.point(null, schema)) this.repaint(); }

  private repaint(still = true) { this.points?.paint({ ...this.vb, k: this.svg.clientWidth / this.vb.w }, still); }

  /** O enquadramento do mapa inteiro ou de um schema dele. */
  private frameOf(schema: string | null): { x: number; y: number; w: number; h: number } {
    const r = this.svg.getBoundingClientRect(), area = schema && this.points!.area(schema), b = area || this.box!, [mx, my, most] = area ? [Math.min(220, r.width * 0.2), 96, 3.2] : [16, 12, 2];
    const k = Math.min((r.width - mx) / Math.max(b.x2 - b.x, 1), (r.height - my) / Math.max(b.y2 - b.y, 1), most), w = r.width / k, h = r.height / k;
    return { x: (b.x + b.x2) / 2 - w / 2, y: (b.y + b.y2) / 2 - h / 2, w, h };
  }

  /** O que está debaixo do mouse no mapa de pontos: um ponto ou o nome de um schema. */
  private under(e: MouseEvent) {
    const r = this.svg.getBoundingClientRect(), k = r.width / this.vb.w || 1;
    const schema = (e.target as Element).closest?.<SVGElement>(".dg-name")?.dataset.schema ?? null;
    return { schema, hit: schema ? null : this.points!.at(this.vb.x + (e.clientX - r.left) / k, this.vb.y + (e.clientY - r.top) / k, 6 / k) };
  }

  // --- câmera ----------------------------------------------------------------

  private apply() {
    const { x, y, w, h } = this.vb, k = this.svg.clientWidth / w;
    this.svg.setAttribute("viewBox", `${x} ${y} ${w} ${h}`);
    this.svg.classList.toggle("far", k < FAR);
    this.on.zoom(Math.round(k * 100));
    if (this.points) {   // os nomes das tabelas só entram quando a câmera para
      this.repaint(false);
      clearTimeout(this.settle);
      this.settle = window.setTimeout(() => this.repaint(), 90);
    }
  }

  /** Enquadra o desenho. `all`: mostra tudo mesmo que fique pequeno; sem ele, o foco abre com pelo menos 50% de zoom, na tabela do centro. */
  fit(all = false) {
    cancelAnimationFrame(this.flight);
    this.moved = false;
    const r = this.svg.getBoundingClientRect(), b = this.box, c = this.center;
    if (!b || !r.width) return;
    if (this.points) { this.vb = this.frameOf(all ? null : this.picked); this.apply(); return; }
    const whole = Math.min(r.width / (b.x2 - b.x), r.height / (b.y2 - b.y), 1.25);
    const k = all || !c ? whole : Math.max(whole, READABLE);
    const w = r.width / k, h = r.height / k;
    let cx = (b.x + b.x2) / 2, cy = (b.y + b.y2) / 2;
    if (c && k > whole) {
      // Na tabela do centro, sem gastar tela com o vazio depois da borda do desenho.
      const hold = (v: number, half: number, from: number, to: number) => Math.min(Math.max(v, from + half), to - half);
      if (w < b.x2 - b.x) cx = hold(c.x, w / 2, b.x, b.x2);
      if (h < b.y2 - b.y) cy = hold(c.h < h - 40 ? c.y + c.h / 2 : c.y + h / 2 - 20, h / 2, b.y, b.y2);
    }
    this.vb = { x: cx - w / 2, y: cy - h / 2, w, h };
    this.apply();
  }

  /** Vai suave até uma área. Se ela está longe, abre um pouco o zoom no caminho, para dar noção de onde se está indo. */
  private fly(area: Box, k?: number) {
    cancelAnimationFrame(this.flight);
    const r = this.svg.getBoundingClientRect();
    if (!r.width) return;
    const zoom = k ?? Math.min(r.width / (area.x2 - area.x), r.height / (area.y2 - area.y), 1), w = r.width / zoom, h = r.height / zoom;
    const from = { x: this.vb.x + this.vb.w / 2, y: this.vb.y + this.vb.h / 2, w: this.vb.w }, to = { x: (area.x + area.x2) / 2, y: (area.y + area.y2) / 2 };
    const distance = Math.hypot(to.x - from.x, to.y - from.y) / Math.max(from.w, w), lift = Math.min(0.9, Math.max(0, distance - 0.6) * 0.5);
    const time = this.calm ? 0 : 420 + Math.min(380, distance * 160), start = performance.now();
    const step = (now: number) => {
      const u = time ? Math.min(1, Math.max(0, now - start) / time) : 1, e = u < 0.5 ? 4 * u ** 3 : 1 - (-2 * u + 2) ** 3 / 2;
      const nw = Math.exp(Math.log(from.w) * (1 - e) + Math.log(w) * e + Math.sin(Math.PI * e) * lift), nh = nw * h / w;
      this.vb = { x: from.x + (to.x - from.x) * e - nw / 2, y: from.y + (to.y - from.y) * e - nh / 2, w: nw, h: nh };
      this.apply();
      if (u < 1) this.flight = requestAnimationFrame(step);
    };
    step(start);
  }

  zoomBy(factor: number, clientX?: number, clientY?: number) {
    cancelAnimationFrame(this.flight);
    this.moved = true;
    const r = this.svg.getBoundingClientRect(), { vb } = this;
    if (!r.width) return;
    const u = clientX === undefined ? 0.5 : (clientX - r.left) / r.width, v = clientY === undefined ? 0.5 : (clientY - r.top) / r.height;
    const w = Math.min(Math.max(vb.w * factor, r.width / (this.points ? 6 : 3)), r.width / 0.02), h = w * vb.h / vb.w;
    this.vb = { x: vb.x + (vb.w - w) * u, y: vb.y + (vb.h - h) * v, w, h };
    this.apply();
  }

  // --- mouse, toque e teclado -------------------------------------------------

  private listen() {
    const { svg } = this, { signal } = this.off, fingers = new Map<number, [number, number]>();
    let moved = 0, held: string | null = null;
    svg.addEventListener("wheel", (e) => {
      e.preventDefault();
      this.zoomBy(Math.exp(Math.max(-60, Math.min(60, e.deltaY)) * 0.003), e.clientX, e.clientY);
    }, { passive: false, signal });
    svg.addEventListener("pointerdown", (e) => {
      const el = e.target as Element;
      if (!fingers.size) {
        moved = 0; held = null; cancelAnimationFrame(this.flight);
        if (e.button === 0 && this.live) held = el.closest<SVGElement>(".dg-card")?.dataset.id ?? null;
      }
      fingers.set(e.pointerId, [e.clientX, e.clientY]);
    }, { signal });
    window.addEventListener("pointermove", (e) => {
      const p = fingers.get(e.pointerId);
      if (!p) return;
      const r = svg.getBoundingClientRect(), dx = e.clientX - p[0], dy = e.clientY - p[1], kx = this.vb.w / (r.width || 1), ky = this.vb.h / (r.height || 1);
      const other = [...fingers].find(([k]) => k !== e.pointerId)?.[1];
      if (other) {   // dois dedos: zoom
        held = null; moved = DRAG + 1;
        const a = Math.hypot(p[0] - other[0], p[1] - other[1]), b = Math.hypot(e.clientX - other[0], e.clientY - other[1]);
        if (b > 5) this.zoomBy(a / b, other[0], other[1]);
      } else {
        moved += Math.abs(dx) + Math.abs(dy);
        const card = held ? this.live?.cards.get(held) : null, dragging = moved > DRAG;
        if (dragging) svg.classList.add("dragging");
        if (card && held) {
          if (dragging) {
            card.card.x += dx * kx; card.card.y += dy * ky;
            card.el.setAttribute("transform", `translate(${card.card.x},${card.card.y})`);
            card.arrows.forEach((a) => { this.loosen(a); this.trace(a); });
          }
        } else { this.moved = true; this.vb.x -= dx * kx; this.vb.y -= dy * ky; this.apply(); }
      }
      fingers.set(e.pointerId, [e.clientX, e.clientY]);
    }, { signal });
    for (const end of ["pointerup", "pointercancel"] as const) window.addEventListener(end, (e) => {
      if (!fingers.delete(e.pointerId)) return;
      if (held && moved > DRAG && this.live) this.box = boundsOf([...this.live.cards.values()].map((x) => x.card), 50);
      held = null;
      svg.classList.remove("dragging");
    }, { signal });
    svg.addEventListener("pointermove", (e) => {
      if (!this.points || fingers.size || e.pointerType !== "mouse") return;
      const { schema, hit } = this.under(e);
      svg.classList.toggle("pointing", !!schema || !!hit);
      if (this.points.point(hit, schema)) this.repaint();
    }, { signal });
    svg.addEventListener("pointerover", (e) => { if (!this.points && e.pointerType === "mouse" && !fingers.size) this.highlight(e.target as Element); }, { signal });
    svg.addEventListener("pointerleave", () => this.highlight(null), { signal });
    // Só o foco do teclado acende: o que vem do mouse redesenharia os nomes no meio do clique, e o clique se perderia.
    svg.addEventListener("focusin", (e) => { if (!fingers.size) this.highlight(e.target as Element); }, { signal });
    svg.addEventListener("focusout", () => { if (!fingers.size) this.highlight(null); }, { signal });
    svg.addEventListener("click", (e) => {
      if (moved > DRAG) return;
      if (!this.points) return this.click(e.target as Element);
      const { schema, hit } = this.under(e), to = schema ?? hit;
      if (to) this.on.open(to);
    }, { signal });
    svg.addEventListener("keydown", (e) => {
      if (e.key !== "Enter" && e.key !== " ") return;
      e.preventDefault(); moved = 0;
      this.click(e.target as Element);
    }, { signal });
  }

  private click(el: Element) {
    const card = el.closest<SVGElement>(".dg-card"), id = card?.dataset.id;
    if (!this.live) {
      if (el.closest(".dg-expand")) this.on.expand();
      else if (id && !card!.classList.contains("focus")) this.on.open(id);
      return;
    }
    if (!id) return this.select(null);
    const to = el.closest<SVGElement>("[data-go]")?.dataset.go;
    if (to) { if (!this.goTo(to)) this.on.open(to); return; }
    if (el.closest(".dg-expand")) {
      const full = !this.live.cards.get(id)!.card.open;
      this.live.foundIn = null;
      this.redraw(id, { full }, false);
    }
    this.select(id);
  }

  // --- exportar --------------------------------------------------------------

  /** Uma cópia do desenho inteiro com as cores já resolvidas, para o arquivo abrir igual fora do hub. */
  snapshot(): { text: string; w: number; h: number } | null {
    const { svg } = this, frame = this.points && this.box ? this.frameOf(this.picked) : null;
    // No mapa de pontos sai o enquadramento da tela aberta, com os nomes do tamanho que têm nele.
    const box = frame ? { x: frame.x, y: frame.y, x2: frame.x + frame.w, y2: frame.y + frame.h } : this.box, scale = frame ? svg.clientWidth / frame.w : 1;
    if (!box) return null;
    this.highlight(null);
    if (frame) this.points!.paint({ ...frame, k: scale }, true);
    this.live?.root.classList.remove("lit");
    const far = svg.classList.contains("far");
    svg.classList.remove("far"); svg.classList.add("still");
    const copy = svg.cloneNode(true) as SVGSVGElement, targets = copy.querySelectorAll<SVGElement>("*");
    svg.querySelectorAll("*").forEach((source, i) => {
      const style = getComputedStyle(source), target = targets[i];
      for (const p of EXPORTED) { const v = style.getPropertyValue(p); if (v) target.style.setProperty(p, v); }
      for (const a of ["class", "tabindex", "role"]) target.removeAttribute(a);
    });
    svg.classList.toggle("far", far); svg.classList.remove("still");
    const w = Math.ceil(box.x2 - box.x), h = Math.ceil(box.y2 - box.y);
    for (const a of ["class", "aria-label", "role"]) copy.removeAttribute(a);
    copy.setAttribute("xmlns", "http://www.w3.org/2000/svg");
    copy.setAttribute("viewBox", `${box.x} ${box.y} ${w} ${h}`);
    copy.setAttribute("width", String(Math.ceil(w * scale))); copy.setAttribute("height", String(Math.ceil(h * scale)));
    copy.insertAdjacentHTML("afterbegin", `<rect x="${box.x}" y="${box.y}" width="${w}" height="${h}" fill="${getComputedStyle(svg).backgroundColor}"/>`);
    this.highlight(null);
    if (frame) this.repaint();
    return { text: new XMLSerializer().serializeToString(copy), w: Math.ceil(w * scale), h: Math.ceil(h * scale) };
  }
}

/** Visto de longe, o nome da tabela ocupa o cabeçalho inteiro, na maior letra que couber. As colunas continuam à vista. */
const farTitle = (c: Card) => { const size = Math.min(26, (c.w - 20) / (c.name.length * 0.58)); return `<text class="dg-far" x="${c.w / 2}" y="${(HEAD / 2 + size * 0.35).toFixed(1)}" font-size="${size.toFixed(1)}" font-weight="650" text-anchor="middle">${esc(c.name)}</text>`; };

/** Uma seta do foco: trechos retos com os cantos arredondados, bolinha na FK e ponta na PK. */
const arrowSvg = ({ relation, points }: Arrow) => `<g class="dg-arrow" data-from="${esc(relation.from)}" data-to="${esc(relation.to)}">${arrowPath(points)}</g>`;
function arrowPath(points: Point[]): string {
  const P = points.map((p) => [...p]), n = P.length - 1, [tx, ty] = P[n], dir = Math.sign(P[n - 1][0] - tx) || 1;
  P[n][0] += dir * 9;
  let d = `M${P[0]}`;
  for (let i = 1; i < n; i++) {
    const [a, p, b] = [P[i - 1], P[i], P[i + 1]], far = (u: number[]) => Math.abs(p[0] - u[0]) + Math.abs(p[1] - u[1]), r = Math.min(7, far(a) / 2, far(b) / 2);
    const toward = (u: number[]) => `${p[0] + Math.sign(u[0] - p[0]) * r} ${p[1] + Math.sign(u[1] - p[1]) * r}`;
    d += `L${toward(a)}Q${p} ${toward(b)}`;
  }
  return `<path d="${d}L${P[n]}"/><path class="tip" d="M${tx} ${ty}l${dir * 10} -5v10z"/><circle cx="${P[0][0]}" cy="${P[0][1]}" r="3"/>`;
}
