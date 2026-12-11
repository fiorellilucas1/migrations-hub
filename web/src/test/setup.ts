import "@testing-library/jest-dom/vitest";
import { cleanup } from "@testing-library/react";
import { afterEach, vi } from "vitest";
import { holdConfig } from "../components/HoldButton";

// Botões de segurar: nos testes de tela, a duração cai para milissegundos (ver hold.ts).
holdConfig.scale = 0.005;

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  localStorage.clear();   // rascunho da requisição nova e outras escolhas do navegador não passam de um teste a outro
});
