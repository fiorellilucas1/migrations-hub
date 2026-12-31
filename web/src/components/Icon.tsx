/** Ícones de traço do menu e da home. Decorativos: quem dá o nome é o texto ao lado. */
const PATHS = {
  home: "M4 11l8-7 8 7v9h-5v-6H9v6H4z",
  requests: "M4 6h16M4 12h16M4 18h10",
  queue: "M4 13l3-8h10l3 8v6H4zM4 13h5l1 3h4l1-3h5",
  versions: "M6 8.500v7M18 11.500c0 4-6 3-9.500 5M3.500 6a2.500 2.500 0 1 0 5 0a2.500 2.500 0 1 0-5 0M3.500 18a2.500 2.500 0 1 0 5 0a2.500 2.500 0 1 0-5 0M15.500 9a2.500 2.500 0 1 0 5 0a2.500 2.500 0 1 0-5 0",
  databases: "M5 6c0-1.700 3.100-3 7-3s7 1.300 7 3-3.100 3-7 3-7-1.300-7-3zM5 6v12c0 1.700 3.100 3 7 3s7-1.300 7-3V6M5 12c0 1.700 3.100 3 7 3s7-1.300 7-3",
  diagram: "M3 4h7v5H3zM14 15h7v5h-7zM14 4h7v5h-7zM10 6.500h4M6.500 9v8.500H14",
  people: "M8.500 8a3.500 3.500 0 1 0 7 0a3.500 3.500 0 1 0-7 0M5 20c.8-4 3.600-6 7-6s6.200 2 7 6",
  plug: "M9 7V3M15 7V3M6 7h12v4a6 6 0 0 1-12 0zM12 17v4",
  pulse: "M3 12h4l3-7 4 14 3-7h4",
  plus: "M12 5v14M5 12h14",
  alert: "M12 4l9 16H3zM12 10v4M12 17v.010",
  deploy: "M12 16V4M7 9l5-5 5 5M5 20h14",
  check: "M5 12.500l4.500 4.500L19 7.500",
  cross: "M6 6l12 12M18 6L6 18",
  download: "M12 4v12M7 11l5 5 5-5M5 20h14",
  back: "M19 12H5M11 6l-6 6 6 6",
  right: "M9 6l6 6-6 6",
  down: "M6 9l6 6 6-6",
  exit: "M14 4h5v16h-5M10 8l-4 4 4 4M6 12h9",
} as const;
export type IconName = keyof typeof PATHS;

export function Icon({ name, size = 18, className }: { name: IconName; size?: number; className?: string }) {
  return (
    <svg className={className} width={size} height={size} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth={1.75}
      strokeLinecap="round" strokeLinejoin="round" aria-hidden="true" style={{ flex: "none" }}><path d={PATHS[name]} /></svg>
  );
}
