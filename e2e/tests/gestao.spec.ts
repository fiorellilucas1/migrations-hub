import { expect, test, type Page } from "@playwright/test";

/**
 * Tela Gestão, de ponta a ponta, no hub de pé.
 *
 * Entra como o usuário inicial (`hub-inicial`: gestor e "entrar como"), pelo GET /api/v1/auth/bootstrap, que
 * funciona em qualquer HUB_AUTH_MODE enquanto ele existir e estiver ativo. Usa o dev do seed `dev-igor-matos`
 * como alvo: muda uma permissão dele, confere que ficou gravada e desfaz no fim.
 */
const ALVO = "dev-igor-matos";

async function entrarComoGestor(page: Page) {
  await page.goto("/api/v1/auth/bootstrap");
  await expect(page.getByRole("link", { name: "Requisições" })).toBeVisible();
}

async function abrirGestao(page: Page) {
  await page.getByRole("link", { name: "Gestão" }).click();
  await expect(page.getByRole("heading", { name: "Gestão" })).toBeVisible();
  await expect(page.getByRole("combobox", { name: /^Cargo de / }).first()).toBeVisible();
}

const linhas = (page: Page) => page.getByRole("combobox", { name: /^Cargo de / });

test.beforeEach(async ({ page }) => {
  await entrarComoGestor(page);
});

test("a aba Gestão fica depois de Matriz e abre a tela", async ({ page }) => {
  const nav = page.getByRole("navigation").first();
  const abas = await nav.getByRole("link").allTextContents();
  expect(abas.indexOf("Gestão")).toBe(abas.indexOf("Matriz") + 1);
  await abrirGestao(page);
  await expect(page).toHaveURL(/\/gestao$/);
  await expect(page.getByText("Tudo salvo")).toBeVisible();
});

test("lista 8 por página e pagina", async ({ page }) => {
  await abrirGestao(page);
  const faixa = await page.getByText(/^\d+–\d+ de \d+$/).textContent();
  const total = Number(faixa!.split(" de ")[1]);
  await expect(linhas(page)).toHaveCount(Math.min(8, total));
  test.skip(total <= 8, "precisa de mais de 8 usuários para ter a página 2");

  const paginacao = page.getByRole("navigation", { name: "Paginação" });
  await expect(paginacao.getByRole("button", { name: "Anterior" })).toBeDisabled();
  await paginacao.getByRole("button", { name: "2", exact: true }).click();
  await expect(page.getByText(new RegExp(`^9–\\d+ de ${total}$`))).toBeVisible();
  await expect(linhas(page)).toHaveCount(Math.min(8, total - 8));
  await expect(paginacao.getByRole("button", { name: "2", exact: true })).toHaveAttribute("aria-current", "page");
});

test("a busca filtra por login ou nome", async ({ page }) => {
  await abrirGestao(page);
  await page.getByRole("searchbox", { name: /Buscar usuário/ }).fill("igor");
  await expect(linhas(page)).toHaveCount(1);
  await expect(page.getByRole("combobox", { name: `Cargo de ${ALVO}` })).toBeVisible();

  await page.getByRole("searchbox", { name: /Buscar usuário/ }).fill("ninguem-com-esse-nome");
  await expect(page.getByText(/Nenhum usuário com/)).toBeVisible();
});

test("muda uma permissão, salva, continua gravada e desfaz", async ({ page }) => {
  await abrirGestao(page);
  await page.getByRole("searchbox", { name: /Buscar usuário/ }).fill(ALVO);
  const chave = page.getByRole("switch", { name: `Deploy em stg — ${ALVO}` });
  await expect(linhas(page)).toHaveCount(1);
  const antes = (await chave.getAttribute("aria-checked")) === "true";

  await chave.click();
  await expect(chave).toHaveAttribute("aria-checked", String(!antes));
  await expect(page.getByText("1 alteração não salva")).toBeVisible();
  await page.getByRole("button", { name: "Salvar alterações" }).click();
  await expect(page.getByText("1 alteração salva.")).toBeVisible();

  await page.reload();
  await page.getByRole("searchbox", { name: /Buscar usuário/ }).fill(ALVO);
  await expect(linhas(page)).toHaveCount(1);
  await expect(chave).toHaveAttribute("aria-checked", String(!antes));   // gravou no banco

  await chave.click();   // volta como estava
  await page.getByRole("button", { name: "Salvar alterações" }).click();
  await expect(page.getByText("1 alteração salva.")).toBeVisible();
  await expect(chave).toHaveAttribute("aria-checked", String(antes));
});

test("descartar volta o que não foi salvo; leitor fica sem permissões", async ({ page }) => {
  await abrirGestao(page);
  await page.getByRole("searchbox", { name: /Buscar usuário/ }).fill(ALVO);
  await expect(linhas(page)).toHaveCount(1);
  const perfil = page.getByRole("combobox", { name: `Cargo de ${ALVO}` });
  const original = await perfil.inputValue();

  await perfil.selectOption("viewer");
  await expect(page.getByRole("switch", { name: `Criar — ${ALVO}` })).toHaveAttribute("aria-checked", "false");
  await expect(page.getByRole("switch", { name: `Criar — ${ALVO}` })).toBeDisabled();
  await expect(page.getByText(/alteraç(ão|ões) não salva/)).toBeVisible();

  await page.getByRole("button", { name: "Descartar" }).click();
  await expect(perfil).toHaveValue(original);
  await expect(page.getByText("Tudo salvo")).toBeVisible();
});

test("o gestor não tira o próprio acesso", async ({ page }) => {
  await abrirGestao(page);
  await page.getByRole("searchbox", { name: /Buscar usuário/ }).fill("hub-inicial");
  await expect(page.getByRole("switch", { name: "Gestor — hub-inicial" })).toBeDisabled();
  await expect(page.getByRole("switch", { name: "Ativo — hub-inicial" })).toBeDisabled();
  await expect(page.getByRole("switch", { name: "Criar — hub-inicial" })).toBeDisabled();
  await expect(page.getByRole("combobox", { name: "Cargo de hub-inicial" })).toBeDisabled();
});

test("quem não é gestor não vê a aba e /gestao volta para Requisições", async ({ page }) => {
  await page.getByRole("combobox", { name: "Trocar de usuário" }).selectOption({ label: `${ALVO} (dev)` });
  await expect(page.getByRole("status").filter({ hasText: `Você está como ${ALVO}` })).toBeVisible();
  await expect(page.getByRole("link", { name: "Gestão" })).toHaveCount(0);

  await page.goto("/gestao");
  await expect(page.getByRole("heading", { name: "Requisições" })).toBeVisible();
  await expect(page).not.toHaveURL(/\/gestao$/);

  await page.getByRole("button", { name: /^Voltar para / }).click();
  await expect(page.getByRole("link", { name: "Gestão" })).toBeVisible();
});
