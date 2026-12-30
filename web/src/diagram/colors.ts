import type { SchemaData } from "./model";

/**
 * A cor de cada schema, a mesma no mapa, nos cartões e nas listas. Ninguém cadastra nada: um schema novo ganha sozinho uma cor
 * sorteada, longe das que já existem, do fundo e do cinza (o cinza é só do granulado do mapa, que não é tabela).
 * Cada cor tem um tom para o tema claro e outro para o escuro: `light-dark(claro, escuro)`.
 */
type Lab = [number, number, number];
type Tone = { light: string; dark: string };

/** As cores dos primeiros schemas, os maiores da primeira leitura. As outras são sorteadas. */
const FIRST: Tone[] = [
  { light: "#6b5236", dark: "#e9e2d6" }, { light: "#ff8805", dark: "#ff9a2b" }, { light: "#ff5584", dark: "#ff5f8c" }, { light: "#73c000", dark: "#7fd000" },
  { light: "#df89ff", dark: "#df89ff" }, { light: "#cf958e", dark: "#d9aaa5" }, { light: "#00c4ff", dark: "#1fccff" },
];
const PANEL: Tone = { light: "#ffffff", dark: "#17171f" };   // o fundo do mapa
const DUST: Tone = { light: "#c0c0c0", dark: "#50505c" };    // o granulado
export const GRAY = `light-dark(${DUST.light}, ${DUST.dark})`;
const APART = 0.09;             // distância mínima entre duas cores; se não couber mais ninguém, ela vai diminuindo
const DRAWS = 200;              // cores sorteadas por schema

export function schemaColors(data: SchemaData): Map<string, string> {
  // Cada um escolhe na ordem em que apareceu: um schema novo, no fim, desvia de todos e não troca a cor de ninguém.
  const order = [...new Set([...data.order, ...data.tables.map((t) => t.schema)])];
  const used: Tone[] = [], colors = new Map<string, string>();
  order.forEach((schema, i) => {
    const tone = FIRST[i] ?? draw(schema, [...FIRST, ...used]);
    used.push(tone);
    colors.set(schema, `light-dark(${tone.light}, ${tone.dark})`);
  });
  return colors;
}

/** O sorteio sai do nome do schema, então é sempre o mesmo: fica a primeira cor longe o bastante das outras nos dois temas. */
function draw(schema: string, others: Tone[]): Tone {
  let seed = 2166136261;
  for (const c of schema) seed = Math.imul(seed ^ c.charCodeAt(0), 16777619) >>> 0;
  const random = () => { seed = (Math.imul(seed, 1664525) + 1013904223) >>> 0; return seed / 4294967296; };
  const near = others.map((o) => [lab(o.light), lab(o.dark)]);
  let best: Tone = FIRST[0], bestRoom = -1;
  for (let i = 0; i < DRAWS; i++) {
    const hue = random() * 360, strong = 0.62 + random() * 0.3, step = Math.floor(random() * 3);
    const tone = { light: hsl(hue, strong, [0.36, 0.48, 0.6][step]), dark: hsl(hue, strong, [0.52, 0.65, 0.78][step]) }, a = lab(tone.light), b = lab(tone.dark);
    if (Math.min(gap(a, lab(PANEL.light)), gap(b, lab(PANEL.dark))) < 0.28 || Math.min(gap(a, lab(DUST.light)), gap(b, lab(DUST.dark)), chroma(a), chroma(b)) < 0.1) continue;
    const room = Math.min(...near.map(([l, d]) => Math.min(gap(a, l), gap(b, d))));
    if (room >= APART) return tone;
    if (room > bestRoom) { bestRoom = room; best = tone; }
  }
  return best;
}

/** O tom da cor que dá para ler como texto, nos dois temas. */
export function inkOf(color: string): string {
  const [light, dark] = color.match(/#[0-9a-f]{6}/g) ?? ["#55555f", "#b4b4c0"];
  const readable = (hex: string, on: string, to: number) => {
    let c = rgb(hex);
    for (let i = 0; i < 20 && contrast(c, rgb(on)) < 4.6; i++) c = c.map((v) => v + (to - v) * 0.08) as Lab;
    return toHex(c);
  };
  return `light-dark(${readable(light, PANEL.light, 0)}, ${readable(dark, PANEL.dark, 1)})`;
}

const rgb = (hex: string): Lab => [1, 3, 5].map((i) => parseInt(hex.slice(i, i + 2), 16) / 255) as Lab;
const toHex = (c: number[]) => `#${c.map((v) => Math.round(v * 255).toString(16).padStart(2, "0")).join("")}`;
const linear = (c: Lab): Lab => c.map((v) => (v <= 0.04045 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4)) as Lab;
const luminance = (c: Lab) => { const [r, g, b] = linear(c); return 0.2126 * r + 0.7152 * g + 0.0722 * b; };
const contrast = (a: Lab, b: Lab) => { const [x, y] = [luminance(a), luminance(b)]; return (Math.max(x, y) + 0.05) / (Math.min(x, y) + 0.05); };
function hsl(h: number, s: number, l: number): string {
  const f = (n: number) => { const k = (n + h / 30) % 12; return l - s * Math.min(l, 1 - l) * Math.max(-1, Math.min(k - 3, 9 - k, 1)); };
  return toHex([f(0), f(8), f(4)]);
}
/** OKLab: nele, a distância entre duas cores acompanha a diferença que o olho vê. */
function lab(hex: string): Lab {
  const [r, g, b] = linear(rgb(hex));
  const l = Math.cbrt(0.4122214708 * r + 0.5363325363 * g + 0.0514459929 * b), m = Math.cbrt(0.2119034982 * r + 0.6806995451 * g + 0.1073969566 * b), s = Math.cbrt(0.0883024619 * r + 0.2817188376 * g + 0.6299787005 * b);
  return [0.2104542553 * l + 0.793617785 * m - 0.0040720468 * s, 1.9779984951 * l - 2.428592205 * m + 0.4505937099 * s, 0.0259040371 * l + 0.7827717662 * m - 0.808675766 * s];
}
const gap = (a: Lab, b: Lab) => Math.hypot(a[0] - b[0], a[1] - b[1], a[2] - b[2]);
const chroma = (c: Lab) => Math.hypot(c[1], c[2]);
/** Quanto duas cores de schema se parecem, no tema em que elas mais se parecem. */
export const colorGap = (a: string, b: string) => { const [x, y] = [a, b].map((c) => c.match(/#[0-9a-f]{6}/g)!.map(lab)); return Math.min(gap(x[0], y[0]), gap(x[1], y[1])); };
