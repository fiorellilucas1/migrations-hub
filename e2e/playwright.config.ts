import { defineConfig, devices } from "@playwright/test";

/**
 * Roda contra o hub de pé (`docker compose up -d`), em http://127.0.0.1:8080 por padrão.
 * Outro endereço: HUB_E2E_URL=http://... npm test
 */
export default defineConfig({
  testDir: "./tests",
  fullyParallel: false,
  workers: 1,               // os testes mudam permissões de verdade no banco do hub: um de cada vez
  retries: 0,
  reporter: [["list"], ["html", { open: "never" }]],
  use: {
    baseURL: process.env.HUB_E2E_URL ?? "http://127.0.0.1:8080",
    trace: "retain-on-failure",
    screenshot: "only-on-failure",
  },
  projects: [{ name: "chromium", use: { ...devices["Desktop Chrome"], viewport: { width: 1440, height: 900 } } }],
});
