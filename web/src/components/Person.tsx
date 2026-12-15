/** Iniciais do login, sem o prefixo do papel: dev-ana → AN, dba-yuri-feital → YF. */
export function initialsOf(login: string) {
  const parts = login.replace(/^(dev|dba)-/, "").split(/[-_.]+/).filter(Boolean);
  return (parts.length > 1 ? parts[0][0] + parts[1][0] : (parts[0] ?? login).slice(0, 2)).toUpperCase();
}

export function Person({ login }: { login: string }) {
  return <span className="who-name"><span className="avatar" aria-hidden="true">{initialsOf(login)}</span><span>{login}</span></span>;
}
