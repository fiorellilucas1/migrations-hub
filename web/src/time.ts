/** "há 12 min": o tempo de um jeito que se lê de relance. A data inteira fica no `title`. */
export function timeAgo(iso: string | null | undefined, now = Date.now()): string {
  if (!iso) return "—";
  const min = Math.floor((now - new Date(iso).getTime()) / 60_000);
  if (min < 1) return "agora";
  if (min < 60) return `há ${min} min`;
  const h = Math.floor(min / 60);
  if (h < 24) return `há ${h} h`;
  const d = Math.floor(h / 24);
  if (d === 1) return "ontem";
  return d < 30 ? `há ${d} dias` : new Date(iso).toLocaleDateString("pt-BR");
}
