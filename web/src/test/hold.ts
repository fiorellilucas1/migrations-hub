import { fireEvent } from "@testing-library/react";

/** Segura um HoldButton até confirmar. Com holdConfig.scale baixo (setup.ts), leva alguns ms. */
export async function hold(el: HTMLElement) {
  fireEvent.pointerDown(el);
  await new Promise((r) => setTimeout(r, 80));
  fireEvent.pointerUp(el);
}
