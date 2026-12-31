import { cloneElement, useId, type ReactElement } from "react";

/** Uma explicação curta que aparece com o mouse (ou o foco do teclado) em cima do controle. */
export function Tip({ text, children }: { text: string; children: ReactElement<{ "aria-describedby"?: string }> }) {
  const id = useId();
  return <span className="dg-tip">{cloneElement(children, { "aria-describedby": id })}<span role="tooltip" id={id}>{text}</span></span>;
}
