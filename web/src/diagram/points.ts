import { SPECK, type Cloud, type CloudGroup, type Dot, type XY } from "./cloud";
import { GRAY, inkOf } from "./colors";
import type { Box } from "./layout";
import { byDegree, nameOf, schemaOf, type Model } from "./model";

/**
 * O mapa de pontos na tela (o cálculo está em cloud.ts). Só as tabelas são elementos e respondem ao mouse; o granulado de cada
 * grupo é um <path> só. O realce troca cores por classe e desenha o que está aceso numa camada por cima.
 */
type Camera = { x: number; y: number; w: number; h: number; k: number };

const CELL = 40;
const esc = (v: string) => v.replace(/[&<>"']/g, (c) => `&#${c.charCodeAt(0)};`);

/** De perto, o ponto cresce menos que o espaço entre eles: sobra lugar para os nomes. */
const shrink = (k: number) => Math.min(1, k ** -0.3);
/** O granulado encolhe mais ainda: de perto, só as tabelas interessam. */
const fine = (k: number) => SPECK * 2 * Math.min(1, k ** -0.75);
/** Um grão é um traço de tamanho zero com a ponta redonda. */
const grains = (cls: string, list: XY[]) => (list.length ? `<path class="${cls}" stroke-linecap="round" stroke-width="${SPECK * 2}" d="${list.map((p) => `M${p.x.toFixed(1)} ${p.y.toFixed(1)}h0`).join("")}"/>` : "");

export class Points {
  readonly box: Box;
  private readonly root: SVGGElement;
  private readonly groups = new Map<string, { group: CloudGroup; el: Element; box: Box }>();
  private readonly spots = new Map<string, Dot>();
  private readonly cells = new Map<number, Dot[]>();   // as tabelas, por pedaço do mapa
  private readonly ink = new Map<number, Dot[]>();     // tudo que tem tinta: os nomes desviam
  private schema: string | null = null;     // o schema aberto
  private lit: string | null = null;        // o schema com o mouse em cima
  private hot: string | null = null;        // a tabela com o mouse em cima
  private found = new Set<string>();        // o que a busca achou

  private readonly cloud: Cloud;

  constructor(svg: SVGSVGElement, readonly model: Model, readonly colors: Map<string, string>, whole: Cloud) {
    // O que os filtros escondem some do mapa, e o resto não muda de lugar.
    const shown = new Set([...model.bySchema.values()].flat()), seen = (d: Dot) => shown.has(d.id);
    this.cloud = { ...whole, groups: whole.groups.map((g) => ({ ...g, tables: g.tables.filter(seen), loose: g.loose.filter(seen) })).filter((g) => g.tables.length + g.loose.length) };
    this.box = this.cloud.box;
    svg.innerHTML = `<g class="dg-points" style="--off:${GRAY}">${grains("dg-field", this.cloud.field)}${this.cloud.groups.map((g) => `<g class="dg-group${g.main ? " main" : ""}" data-schema="${esc(g.schema)}" style="--c:${this.color(g.schema)}">`
      + `${grains("dg-grain", g.grain)}${[...g.tables, ...g.loose].map((t) => `<circle class="dg-table" data-id="${esc(t.id)}" cx="${t.x.toFixed(1)}" cy="${t.y.toFixed(1)}" r="${t.r.toFixed(1)}" style="--r:${t.r.toFixed(1)}px"/>`).join("")}</g>`).join("")}`
      + `<g class="dg-lit" pointer-events="none"></g><g class="dg-names"></g></g>`;
    this.root = svg.firstElementChild as SVGGElement;
    this.cloud.groups.forEach((group, i) => {
      const tables = [...group.tables, ...group.loose], all = group.tables.length ? [...group.tables, ...group.grain.map((p) => ({ ...p, r: SPECK }))] : group.loose;
      this.groups.set(group.schema, { group, el: this.root.querySelectorAll(".dg-group")[i], box: { x: Math.min(...all.map((p) => p.x - p.r)), y: Math.min(...all.map((p) => p.y - p.r)), x2: Math.max(...all.map((p) => p.x + p.r)), y2: Math.max(...all.map((p) => p.y + p.r)) } });
      for (const t of tables) { this.spots.set(t.id, t); this.keep(this.cells, t); this.keep(this.ink, t); }
      for (const p of group.grain) this.keep(this.ink, { ...p, id: "", r: SPECK });
    });
    for (const p of this.cloud.field) this.keep(this.ink, { ...p, id: "", r: SPECK });
  }

  private color(schema: string) { return this.colors.get(schema)!; }
  private cell = (x: number, y: number) => Math.floor(x / CELL) * 4096 + Math.floor(y / CELL);
  private keep(cells: Map<number, Dot[]>, s: Dot) { const c = this.cell(s.x, s.y), list = cells.get(c); if (list) list.push(s); else cells.set(c, [s]); }
  private near(x: number, y: number, x2: number, y2: number, cells = this.cells): Dot[] {
    const out: Dot[] = [];
    for (let i = Math.floor(x / CELL); i <= Math.floor(x2 / CELL); i++) for (let j = Math.floor(y / CELL); j <= Math.floor(y2 / CELL); j++) for (const s of cells.get(i * 4096 + j) ?? []) out.push(s);
    return out;
  }

  /** A tabela mais perto do mouse. */
  at(x: number, y: number, slack: number): string | null {
    let best: Dot | null = null, bd = slack;
    for (const s of this.near(x - CELL, y - CELL, x + CELL, y + CELL)) { const d = Math.hypot(s.x - x, s.y - y) - s.r; if (d < bd) { bd = d; best = s; } }
    return best && best.id;
  }

  /** A área de um schema, com o granulado. */
  area(schema: string): Box | null { return this.groups.get(schema)?.box ?? null; }

  open(schema: string | null) { this.schema = schema; this.hot = null; this.lit = null; }
  point(hot: string | null, lit: string | null = null): boolean {
    if (hot === this.hot && lit === this.lit) return false;
    this.hot = hot; this.lit = lit;
    return true;
  }
  mark(ids: Set<string>) { this.found = new Set([...ids].filter((id) => this.spots.has(id))); }

  /** Pinta o que está aceso e escreve os nomes. `still`: a câmera está parada, então cabem os nomes das tabelas. */
  paint(cam: Camera, still: boolean) {
    const { hot, lit, found, schema } = this, only = !hot && !lit && found.size > 0, on = hot || only ? null : lit ?? schema;
    this.root.style.setProperty("--shrink", shrink(cam.k).toFixed(3));
    for (const el of this.root.querySelectorAll(".dg-grain, .dg-field")) el.setAttribute("stroke-width", fine(cam.k).toFixed(2));
    this.root.classList.toggle("open", !!schema && cam.k > 1.2);
    this.root.classList.toggle("dim", !!hot || only || !!on);
    for (const [name, g] of this.groups) g.el.classList.toggle("on", name === on);
    const layer = this.root.querySelector(".dg-lit")!, near = hot ? this.neighbors(hot) : [];
    const dot = (id: string) => { const s = this.spots.get(id); return s ? `<circle class="dg-table" style="--c:${this.color(schemaOf(id))};--r:${s.r}px" cx="${s.x}" cy="${s.y}" r="${s.r}"/>` : ""; };
    if (hot) {
      const a = this.spots.get(hot)!;
      layer.innerHTML = near.map((id) => {
        const b = this.spots.get(id)!, dx = b.x - a.x, dy = b.y - a.y;
        return `<path class="dg-wire" stroke-width="${1.4 / cam.k}" style="--c:${this.color(schemaOf(id))}" d="M${a.x} ${a.y}Q${(a.x + b.x) / 2 - dy * 0.12} ${(a.y + b.y) / 2 + dx * 0.12} ${b.x} ${b.y}"/>`;
      }).join("") + near.map((id) => dot(id)).join("") + dot(hot) + `<circle class="dg-ring" cx="${a.x}" cy="${a.y}" r="${a.r * shrink(cam.k) + 3 / cam.k}" stroke-width="${1.7 / cam.k}"/>`;
    } else layer.innerHTML = only ? [...found].map((id) => dot(id)).join("") : "";
    this.root.querySelector(".dg-names")!.innerHTML = this.names(cam, still, near, on, only);
  }

  private ids(schema: string) { const g = this.groups.get(schema)?.group; return g ? [...g.tables, ...g.loose].map((t) => t.id) : []; }
  private neighbors(id: string) { return [...new Set([...this.model.out(id).map((r) => r.to), ...this.model.into(id).map((r) => r.from)])].filter((x) => x !== id && this.spots.has(x)); }

  /** Os nomes que cabem, em letra do mesmo tamanho em qualquer zoom: cada um só entra num lugar vazio. */
  private names(cam: Camera, still: boolean, near: string[], on: string | null, only: boolean): string {
    const { hot, lit, schema } = this, k = cam.k, z = shrink(k), out: string[] = [], taken: number[][] = [];
    const free = (b: number[]) => !taken.some((o) => b[0] < o[2] && b[2] > o[0] && b[1] < o[3] && b[3] > o[1]);
    const inside = (b: number[]) => b[0] > cam.x + 6 / k && b[2] < cam.x + cam.w - 6 / k && b[1] > cam.y + 4 / k && b[3] < cam.y + cam.h - 4 / k;
    const boxAt = (text: string, x: number, y: number, size: number, anchor: number) => { const w = text.length * size * 0.58 / k, x0 = x - w * anchor; return [x0 - 3 / k, y - size * 0.72 / k, x0 + w + 3 / k, y + size * 0.72 / k]; };
    const write = (text: string, x: number, y: number, size: number, weight: number, { anchor = 0.5, force = false, cls = "", data = "", style = "" } = {}): boolean => {
      const b = boxAt(text, x, y, size, anchor);
      if (!force && (!inside(b) || !free(b))) return false;
      if (force) { const dx = Math.max(0, cam.x + 8 / k - b[0]) - Math.max(0, b[2] - (cam.x + cam.w - 8 / k)); x += dx; b[0] += dx; b[2] += dx; }
      taken.push(b);
      out.push(`<text class="${cls}"${data}${style ? ` style="${style}"` : ""} x="${x.toFixed(1)}" y="${(y + size * 0.35 / k).toFixed(1)}" font-size="${(size / k).toFixed(2)}" stroke-width="${(4.5 / k).toFixed(2)}" font-weight="${weight}" text-anchor="${anchor === 0 ? "start" : anchor === 1 ? "end" : "middle"}">${esc(text)}</text>`);
      return true;
    };

    if (hot) {
      const s = this.spots.get(hot)!, r = s.r * z, below = s.y + r + 30 / k < cam.y + cam.h;
      write(nameOf(hot), s.x, below ? s.y + r + 14 / k : s.y - r - 14 / k, 14, 700, { force: true });
      for (const id of [...near].sort(byDegree(this.model)).slice(0, 24)) { const p = this.spots.get(id)!; write(nameOf(id), p.x, p.y + p.r * z + 11 / k, 12, 500); }
    }
    const lights = new Set(hot ? [schemaOf(hot), ...near.map(schemaOf)] : on ? [on] : []);
    for (const [name, { group, box }] of this.groups) {
      if (name === schema || box.x2 < cam.x || box.x > cam.x + cam.w || box.y2 < cam.y || box.y > cam.y + cam.h) continue;
      const size = group.main ? 16 : 13, w = name.length * size * 0.58 / k / 2, mx = (box.x + box.x2) / 2, my = (box.y + box.y2) / 2, tries: [number, number][] = [];
      for (const step of [12, 24, 38, 56]) { const o = step / k; tries.push([mx, box.y - o], [mx, box.y2 + o], [box.x2 + w + o, my], [box.x - w - o, my], [box.x2 + w * 0.3, box.y - o], [box.x - w * 0.3, box.y - o], [box.x2 + w * 0.3, box.y2 + o], [box.x - w * 0.3, box.y2 + o]); }
      let best: [number, number] | null = null, bd = Infinity;
      if (group.main) { best = [mx, my]; bd = 16; }   // sem lugar limpo em volta, o nome fica no meio do próprio schema
      tries.forEach(([x, y], i) => {
        const b = boxAt(name, x, y, size, 0.5), far = (g: CloudGroup) => Math.min(...(g.tables.length ? g.tables : g.loose).map((t) => Math.hypot(Math.max(b[0] - t.x, 0, t.x - b[2]), Math.max(b[1] - t.y, 0, t.y - b[3])))) * k, own = far(group);
        const stray = this.cloud.groups.some((g) => g !== group && far(g) < own * 1.25);   // o nome tem que ficar mais perto do seu grupo que dos outros
        const cost = own * 0.12 + (stray ? 25 : 0) + (i % 8) * 0.12 + (inside(b) && free(b) ? 0 : 60) + this.near(b[0] - CELL, b[1] - CELL, b[2] + CELL, b[3] + CELL, this.ink).filter((s) => s.x + s.r > b[0] && s.x - s.r < b[2] && s.y + s.r > b[1] && s.y - s.r < b[3]).length * (group.main ? 0.7 : 2);
        if (cost < bd) { bd = cost; best = [x, y]; }
      });
      const faded = (hot || only || on) && !lights.has(name);
      if (best && bd < (name === lit ? 1e9 : group.main ? 45 : 24)) write(name, best[0], best[1], size, 700, { force: true, cls: `dg-name${faded ? " faded" : ""}`, data: ` data-schema="${esc(name)}"`, style: `--ink:${inkOf(this.color(name))}` });
    }
    if (hot || !still) return out.join("");
    const ids = only ? [...this.found] : on && on === schema ? this.ids(schema!) : k > 1.6 ? this.near(cam.x, cam.y, cam.x + cam.w, cam.y + cam.h).map((s) => s.id) : [];
    const sorted = ids.sort(byDegree(this.model)).slice(0, 240);
    for (const id of sorted) { const p = this.spots.get(id)!, r = p.r * z * 0.8; taken.push([p.x - r, p.y - r, p.x + r, p.y + r]); }
    sorted.forEach((id, i) => {
      const p = this.spots.get(id)!, size = i < 8 ? 13 : 12, weight = i < 8 ? 700 : 500, r = p.r * z, gap = r + 11 / k, side = r + 6 / k, name = nameOf(id);
      const places: [number, number, number][] = [[p.x, p.y + gap, 0.5], [p.x, p.y - gap, 0.5], [p.x + side, p.y, 0], [p.x - side, p.y, 1]];
      if (places.some(([x, y, anchor]) => write(name, x, y, size, weight, { anchor })) || i >= 3 || only || on !== schema || k < 1.2) return;
      // As três mais ligadas aparecem mesmo sem lugar vazio: vão onde tapam menos.
      const covered = ([x, y, anchor]: number[]) => { const b = boxAt(name, x, y, size, anchor); return taken.reduce((n, o) => n + Math.max(0, Math.min(b[2], o[2]) - Math.max(b[0], o[0])) * Math.max(0, Math.min(b[3], o[3]) - Math.max(b[1], o[1])), 0); };
      const [x, y, anchor] = places.sort((a, b) => covered(a) - covered(b))[0];
      write(name, x, y, size, weight, { anchor, force: true });
    });
    return out.join("");
  }
}
