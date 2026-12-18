import { act, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { holdConfig, HoldButton } from "../components/HoldButton";

describe("HoldButton", () => {
  let scale = 1;
  beforeEach(() => { scale = holdConfig.scale; holdConfig.scale = 1; vi.useFakeTimers(); });
  afterEach(() => { vi.useRealTimers(); holdConfig.scale = scale; });
  const advance = (ms: number) => act(() => { vi.advanceTimersByTime(ms); });

  it("só confirma depois de segurar o tempo todo", () => {
    const onConfirm = vi.fn();
    render(<HoldButton label="Segure para fazer merge" seconds={2} onConfirm={onConfirm} />);
    const btn = screen.getByRole("button", { name: "Segure para fazer merge" });
    fireEvent.pointerDown(btn);
    advance(1900);
    expect(onConfirm).not.toHaveBeenCalled();
    advance(200);
    expect(onConfirm).toHaveBeenCalledTimes(1);
    advance(3000);
    expect(onConfirm).toHaveBeenCalledTimes(1);
  });

  it("soltar antes do tempo zera e não confirma", () => {
    const onConfirm = vi.fn();
    render(<HoldButton label="Aprovar" seconds={2} onConfirm={onConfirm} />);
    const btn = screen.getByRole("button", { name: "Aprovar" });
    fireEvent.pointerDown(btn);
    advance(1500);
    fireEvent.pointerUp(btn);
    advance(3000);
    expect(onConfirm).not.toHaveBeenCalled();
    fireEvent.pointerDown(btn);       // recomeça do zero
    advance(1500);
    expect(onConfirm).not.toHaveBeenCalled();
    fireEvent.pointerLeave(btn);
    advance(3000);
    expect(onConfirm).not.toHaveBeenCalled();
  });

  it("desistir no meio treme; completar fica verde por um instante", () => {
    render(<HoldButton label="Aprovar" seconds={2} onConfirm={() => {}} />);
    const btn = screen.getByRole("button", { name: "Aprovar" });
    fireEvent.pointerDown(btn);
    advance(30);                      // clique rápido: não treme
    fireEvent.pointerUp(btn);
    expect(btn).not.toHaveClass("shake");
    fireEvent.pointerDown(btn);
    advance(1000);
    expect(btn).toHaveClass("holding");
    fireEvent.pointerUp(btn);
    expect(btn).toHaveClass("shake");
    advance(500);
    expect(btn).not.toHaveClass("shake");
    fireEvent.pointerDown(btn);
    advance(2100);
    expect(btn).toHaveClass("done");
    advance(1500);
    expect(btn).not.toHaveClass("done");
  });

  it("desabilitado não confirma", () => {
    const onConfirm = vi.fn();
    render(<HoldButton label="Aprovar" disabled onConfirm={onConfirm} />);
    const btn = screen.getByRole("button", { name: "Aprovar" });
    expect(btn).toBeDisabled();
    fireEvent.pointerDown(btn);
    advance(5000);
    expect(onConfirm).not.toHaveBeenCalled();
  });

  it("funciona segurando Espaço, e soltar a tecla cancela", () => {
    const onConfirm = vi.fn();
    render(<HoldButton label="Voltar" seconds={3} tone="danger" onConfirm={onConfirm} />);
    const btn = screen.getByRole("button", { name: "Voltar" });
    expect(btn).toHaveClass("danger");
    fireEvent.keyDown(btn, { key: " " });
    advance(1000);
    fireEvent.keyUp(btn, { key: " " });
    advance(3000);
    expect(onConfirm).not.toHaveBeenCalled();
    fireEvent.keyDown(btn, { key: " " });
    advance(3100);
    expect(onConfirm).toHaveBeenCalledTimes(1);
  });
});
