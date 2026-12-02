import { createContext, useCallback, useContext, useEffect, useState, type ReactNode } from "react";
import { api, ApiError, AUTH_CHECK_EVENT } from "./api";
import type { AuthConfig, User } from "./types";

/** `denied`: a sessão existe mas perdeu o acesso (403: desativado, ou saiu da org). A tela de login mostra o motivo. */
type Session = { me: User | null; loading: boolean; reload: () => void; auth: AuthConfig; denied: string | null };

/** Sem resposta do /auth/config, o front age como no modo github: nada de seletor de usuário. */
const GITHUB: AuthConfig = { mode: "github", org: null };

const Ctx = createContext<Session>({ me: null, loading: true, reload: () => {}, auth: GITHUB, denied: null });

export function SessionProvider({ children }: { children: ReactNode }) {
  const [me, setMe] = useState<User | null>(null);
  const [loading, setLoading] = useState(true);
  const [auth, setAuth] = useState<AuthConfig>(GITHUB);
  const [denied, setDenied] = useState<string | null>(null);
  const reload = useCallback(() => {
    setLoading(true);
    api.me()
      .then((u) => { setMe(u); setDenied(null); })
      .catch((e) => {
        setMe(null);
        setDenied(e instanceof ApiError && e.status === 403 ? e.problem?.detail ?? "Seu acesso ao hub foi bloqueado." : null);
        if (!(e instanceof ApiError && (e.status === 401 || e.status === 403))) console.error(e);
      })
      .finally(() => setLoading(false));
  }, []);
  useEffect(reload, [reload]);
  // Um 401/403 no meio do uso pode ser sessão expirada, desativada ou fora da org: confere o /me de novo.
  // Um 403 de permissão (ex.: DBA sem can_approve) só reconfere e a pessoa continua logada.
  useEffect(() => {
    const check = () => { api.me().then((u) => { setMe(u); setDenied(null); }).catch(() => reload()); };
    window.addEventListener(AUTH_CHECK_EVENT, check);
    return () => window.removeEventListener(AUTH_CHECK_EVENT, check);
  }, [reload]);
  useEffect(() => { api.authConfig().then(setAuth).catch(() => setAuth(GITHUB)); }, []);
  return <Ctx.Provider value={{ me, loading, reload, auth, denied }}>{children}</Ctx.Provider>;
}

export const useSession = () => useContext(Ctx);
