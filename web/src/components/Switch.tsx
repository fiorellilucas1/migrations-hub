/** Chave liga/desliga (`role="switch"`). `changed` marca o que ainda não foi salvo; `tone="bad"` para prod. */
export function Switch({ checked, onChange, label, disabled, changed, tone, title }: {
  checked: boolean;
  onChange: (next: boolean) => void;
  label: string;
  disabled?: boolean;
  changed?: boolean;
  tone?: "bad";
  title?: string;
}) {
  const cls = ["switch", checked && "on", changed && "changed", tone].filter(Boolean).join(" ");
  return (
    <button type="button" role="switch" aria-checked={checked} aria-label={label} title={title} className={cls}
      disabled={disabled} onClick={() => onChange(!checked)}>
      <span className="knob" aria-hidden="true" />
    </button>
  );
}
