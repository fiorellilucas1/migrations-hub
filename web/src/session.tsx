import { createContext, useCallback, useContext, useEffect, useState, type ReactNode } from "react";
import { api, ApiError } from "./api";
import type { User } from "./types";

type Session = { me: User | null; loading: boolean; reload: () => void };

const Ctx = createContext<Session>({ me: null, loading: true, reload: () => {} });

export function SessionProvider({ children }: { children: ReactNode }) {
  const [me, setMe] = useState<User | null>(null);
  const [loading, setLoading] = useState(true);
  const reload = useCallback(() => {
    setLoading(true);
    api.me()
      .then(setMe)
      .catch((e) => {
        setMe(null);
        if (!(e instanceof ApiError && (e.status === 401 || e.status === 403))) console.error(e);
      })
      .finally(() => setLoading(false));
  }, []);
  useEffect(reload, [reload]);
  return <Ctx.Provider value={{ me, loading, reload }}>{children}</Ctx.Provider>;
}

export const useSession = () => useContext(Ctx);
