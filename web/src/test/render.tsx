import { render } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { App } from "../App";
import { SessionProvider } from "../session";

/** Renderiza o app inteiro numa rota, com a sessão vinda da API simulada. */
export function renderAt(path: string) {
  return render(
    <MemoryRouter initialEntries={[path]}>
      <SessionProvider>
        <Routes><Route path="*" element={<App />} /></Routes>
      </SessionProvider>
    </MemoryRouter>,
  );
}
