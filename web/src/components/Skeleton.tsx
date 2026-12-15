/** Enquanto a lista carrega: o formato dela, com um brilho passando. Quem usa leitor de tela ouve "Carregando…". */
export function SkeletonRows({ rows = 6, label = "Carregando…" }: { rows?: number; label?: string }) {
  return (
    <div className="skeleton" role="status">
      <span className="sr-only">{label}</span>
      {Array.from({ length: rows }, (_, i) => (
        <div key={i} className="skeleton-row" aria-hidden="true">
          <span style={{ width: `${[62, 74, 56, 70, 48, 66][i % 6]}%` }} /><span style={{ width: "70%" }} /><span style={{ width: "55%" }} />
        </div>
      ))}
    </div>
  );
}
