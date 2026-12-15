import { useState } from "react";

/** Iniciais do login, sem o prefixo do papel: dev-ana → AN, dba-yuri-feital → YF. */
export function initialsOf(login: string) {
  const parts = login.replace(/^(dev|dba)-/, "").split(/[-_.]+/).filter(Boolean);
  return (parts.length > 1 ? parts[0][0] + parts[1][0] : (parts[0] ?? login).slice(0, 2)).toUpperCase();
}

export function Person({ login }: { login: string }) {
  return <span className="who-name"><span className="avatar" aria-hidden="true">{initialsOf(login)}</span><span>{login}</span></span>;
}

/** A foto do GitHub, pelo id numérico (o login pode mudar). Sem conta no GitHub, ou se a foto não carrega, as iniciais. */
export function GitHubAvatar({ id, login }: { id: number | null; login: string }) {
  const [brokenId, setBrokenId] = useState<number | null>(null);
  if (id === null || id <= 0 || brokenId === id) return <span className="avatar" aria-hidden="true">{initialsOf(login)}</span>;
  return <img className="avatar" src={`https://avatars.githubusercontent.com/u/${id}?s=56`} alt="" width={28} height={28}
    referrerPolicy="no-referrer" onError={() => setBrokenId(id)} />;
}
