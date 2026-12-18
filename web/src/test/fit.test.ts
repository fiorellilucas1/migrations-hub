import { describe, expect, it } from "vitest";
import { fitFont } from "../fit";

describe("fitFont", () => {
  it("número curto fica no máximo; comprido encolhe, sem passar do mínimo", () => {
    expect(fitFont("3.1", 112, 26)).toBe(26);
    expect(fitFont("3342.232", 112, 26)).toBe(23);
    expect(fitFont("3342.232 → 3342.240", 300, 28, 16)).toBe(26);
    expect(fitFont("x".repeat(80), 112, 26)).toBe(13);
  });
});
