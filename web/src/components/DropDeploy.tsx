import { Icon } from "./Icon";

/** A versão pingando no banco, enquanto o deploy aplica. Enfeite: o texto ao lado diz o que está rodando. */
export function DropDeploy({ label }: { label: string }) {
  return (
    <span className="drop" aria-hidden="true">
      <span className="drop-pill">{label}</span><span className="drop-ring" /><Icon name="databases" size={46} className="drop-db" />
    </span>
  );
}
