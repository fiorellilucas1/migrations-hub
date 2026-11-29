import { useRef, type KeyboardEvent } from "react";
import { highlightSql } from "./Code";

/**
 * Editor de SQL sem biblioteca: um textarea transparente por cima do SQL colorido (o mesmo colorizador da
 * prévia e do dry-run), com os números de linha ao lado. A rolagem do texto e das camadas anda junto.
 */
export function CodeEditor({ value, onChange, label, placeholder }: {
  value: string;
  onChange: (v: string) => void;
  label: string;
  placeholder?: string;
}) {
  const layer = useRef<HTMLPreElement>(null);
  const gutter = useRef<HTMLPreElement>(null);
  const lines = Math.max(1, value.split("\n").length);

  function sync(e: React.UIEvent<HTMLTextAreaElement>) {
    const t = e.currentTarget;
    if (layer.current) { layer.current.scrollTop = t.scrollTop; layer.current.scrollLeft = t.scrollLeft; }
    if (gutter.current) gutter.current.scrollTop = t.scrollTop;
  }

  // Tab insere dois espaços em vez de sair do campo.
  function onKeyDown(e: KeyboardEvent<HTMLTextAreaElement>) {
    if (e.key !== "Tab" || e.shiftKey) return;
    e.preventDefault();
    const t = e.currentTarget;
    const { selectionStart: a, selectionEnd: b } = t;
    onChange(value.slice(0, a) + "  " + value.slice(b));
    requestAnimationFrame(() => { t.selectionStart = t.selectionEnd = a + 2; });
  }

  return (
    <div className="code-editor">
      <pre ref={gutter} className="ce-gutter" aria-hidden="true">
        {Array.from({ length: lines }, (_, i) => i + 1).join("\n")}
      </pre>
      <div className="ce-body">
        <pre ref={layer} className="ce-layer" aria-hidden="true">{highlightSql(value)}{"\n"}</pre>
        <textarea aria-label={label} value={value} placeholder={placeholder} spellCheck={false}
          onChange={(e) => onChange(e.target.value)} onScroll={sync} onKeyDown={onKeyDown} />
      </div>
    </div>
  );
}
