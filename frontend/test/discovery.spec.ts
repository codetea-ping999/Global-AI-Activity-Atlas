import { expect, test } from "@playwright/test";

test("searches and opens a canonical detail link with keyboard navigation", async ({
  page,
  context,
}) => {
  await page.goto("/");
  const search = page.getByRole("searchbox");
  await search.fill("bert");
  await search.press("Enter");
  await expect(page.getByText("4 results for “bert”")).toBeVisible();
  await page.getByRole("link", { name: "BERT paper", exact: true }).press("Enter");
  await expect(page.getByRole("heading", { name: "BERT paper" })).toBeVisible();
  await expect(
    page.getByRole("link", { name: "Open original source" }),
  ).toHaveAttribute("href", "https://openalex.org/W200");
  await expect(page.getByText("cc-by", { exact: true })).toBeVisible();

  const detail = await context.newPage();
  await detail.goto("/en/details/research?id=W200");
  await expect(detail.getByRole("heading", { name: "BERT paper" })).toBeVisible();
  await detail.close();

  await page
    .getByRole("button", { name: "Add BERT paper to comparison" })
    .press("Space");
  await expect(
    page.getByRole("button", { name: "Remove BERT paper from comparison" }),
  ).toHaveAttribute("aria-pressed", "true");
});

test("filters by source and follows topic presets within the source", async ({ page }) => {
  await page.goto("/en?q=bert");
  const sources = page.getByRole("navigation", { name: "Filter by source and type" });
  await sources.getByRole("link", { name: "Repositories", exact: true }).click();
  await expect(page.getByText("1 result for “bert”")).toBeVisible();
  await expect(page.getByRole("link", { name: "BERT paper", exact: true })).toHaveCount(0);
  await expect(sources.getByRole("link", { name: "Repositories", exact: true }))
    .toHaveAttribute("aria-current", "page");

  await page.getByRole("link", { name: "RAG & knowledge", exact: true }).click();
  await expect(page.getByText("1 result for “RAG”")).toBeVisible();
  await expect(page.getByRole("link", { name: "atlas-example/bert", exact: true })).toBeVisible();
  const url = new URL(page.url());
  expect(url.searchParams.get("kind")).toBe("repository");
  expect(url.searchParams.get("topic")).toBe("retrieval");
});

test("compares at most three results with refreshed facts on desktop and mobile", async ({
  page,
}) => {
  await page.goto("/en?q=bert");
  for (const title of ["BERT paper", "atlas-example/bert", "atlas-example/bert-model"]) {
    await page.getByRole("button", { name: `Add ${title} to comparison`, exact: true }).click();
  }
  await expect(
    page.getByRole("button", { name: "Add atlas-example/bert-demo to comparison", exact: true }),
  ).toBeDisabled();
  await page.getByRole("link", { name: "Compare (3)", exact: true }).click();
  await expect(page.getByRole("columnheader")).toHaveCount(4);
  await expect(page.getByRole("rowheader", { name: "Implementation maturity" })).toBeVisible();
  await expect(page.getByRole("cell", { name: "BSD-3-Clause", exact: true })).toBeVisible();
  await expect(page.getByRole("cell", { name: "MIT", exact: true })).toHaveCount(0);
  await expect(page.getByRole("cell", { name: "Updated benchmark implementation", exact: true })).toBeVisible();
  await expect(page.getByRole("cell", { name: "Unknown", exact: true }).first()).toBeVisible();
  await expect(page.getByRole("row", { name: /Source last updated/ })
    .getByRole("cell", { name: "May 3, 2026", exact: true })).toBeVisible();

  await page.setViewportSize({ width: 320, height: 860 });
  await page.getByRole("link", { name: "日本語" }).click();
  await expect(page.locator("html")).toHaveAttribute("lang", "ja");
  await expect(page.getByRole("heading", { name: "BERT paper" })).toBeVisible();
  await expect(page.getByText("BSD-3-Clause", { exact: true }).filter({ visible: true })).toBeVisible();
  await expect.poll(() => page.evaluate(() => document.documentElement.scrollWidth)).toBe(320);

  await page.goto("/ja/details/model?id=model%3Aatlas-example%2Fbert");
  await expect(page.getByRole("heading", { name: "atlas-example/bert-model" })).toBeVisible();
  await expect(page.getByRole("link", { name: "元の情報源を開く" }))
    .toHaveAttribute("href", "https://huggingface.co/atlas-example/bert");
});

test("distinguishes partial and failed searches from genuine empty matches", async ({
  page,
  request,
}) => {
  await page.goto("/en?q=temporarily%20unavailable&kind=research");
  await expect(page.getByRole("heading", { name: "Search is temporarily unavailable" })).toBeVisible();
  await page.goto("/en?q=partial");
  await expect(page.getByText("Some sources are unavailable")).toBeVisible();
  await expect(page.getByRole("link", { name: "atlas-example/bert-model", exact: true })).toBeVisible();
  await page.goto("/en?q=missing");
  await expect(page.getByRole("heading", { name: "No results found" })).toBeVisible();
  await page.goto("/en?q=malformed%20link&kind=repository");
  await expect(page.getByRole("heading", { name: "No results found" })).toBeVisible();
  await expect(page.getByText("Unexpected destination")).toHaveCount(0);
  const invalid = await request.get("/api/discover?q=bert&kind=unknown");
  expect(invalid.status()).toBe(422);
});

test("does not show a search snapshot after the indexed detail disappears", async ({ page }) => {
  await page.goto("/en?q=bert");
  await expect(page.getByText("4 results for “bert”")).toBeVisible();
  await page.route((url) => url.pathname === "/api/catalog/item", (route) =>
    route.fulfill({ status: 404, json: { detail: "Not found" } }),
  );
  await page.getByRole("link", { name: "BERT paper", exact: true }).click();
  await expect(page.getByRole("heading", { name: "This result is unavailable" })).toBeVisible();
  await expect(page.getByRole("heading", { name: "BERT paper" })).toHaveCount(0);
});

test("does not render stale comparison facts on failure and drops missing entries on retry", async ({
  page,
}) => {
  await page.goto("/en?q=bert");
  for (const title of ["BERT paper", "atlas-example/bert", "atlas-example/bert-model"]) {
    await page.getByRole("button", { name: `Add ${title} to comparison`, exact: true }).click();
  }

  let serviceUnavailable = true;
  await page.route((url) => url.pathname === "/api/catalog/item", (route) => {
    if (serviceUnavailable) {
      return route.fulfill({ status: 503, json: { detail: "Unavailable" } });
    }
    const id = new URL(route.request().url()).searchParams.get("id");
    return id === "W200"
      ? route.fulfill({ status: 404, json: { detail: "Not found" } })
      : route.continue();
  });
  await page.getByRole("link", { name: "Compare (3)", exact: true }).click();
  await expect(page.getByRole("button", { name: "Try again" })).toBeVisible();
  await expect(page.getByRole("columnheader")).toHaveCount(0);

  serviceUnavailable = false;
  await page.getByRole("button", { name: "Try again" }).click();
  await expect(page.getByRole("columnheader")).toHaveCount(3);
  await expect(page.getByText("BERT paper", { exact: true })).toHaveCount(0);
  await expect(page.getByRole("link", { name: "Compare 2", exact: true })).toBeVisible();
  await page.reload();
  await expect(page.getByRole("columnheader")).toHaveCount(3);
});

test("shows related source evidence on mobile and keeps detail available on failure", async ({
  page,
}) => {
  const errors: string[] = [];
  page.on("pageerror", (error) => errors.push(error.message));
  await page.setViewportSize({ width: 320, height: 860 });
  await page.goto("/ja/details/research?id=W200&q=bert");
  await expect(page.getByRole("heading", { name: "BERT paper" })).toBeVisible();
  const related = page.getByRole("region", { name: "関連資料" });
  await expect(related.getByText("補完する資料 · 未確認")).toBeVisible();
  await expect(related.getByText("Untrusted relation evidence")).toHaveCount(0);
  await expect(
    related.getByRole("link", { name: "atlas-example/bert" }),
  ).toHaveAttribute("href", "https://github.com/atlas-example/bert");
  const evidence = related.getByText("出典と根拠を表示");
  await evidence.focus();
  await page.keyboard.press("Enter");
  await expect(related.getByRole("link", { name: "OpenAlex" })).toHaveAttribute(
    "href",
    "https://openalex.org/W200",
  );
  await expect(related.getByText("観測日").first()).toBeVisible();
  const reportLink = await related
    .getByRole("link", { name: "関連づけを報告" })
    .getAttribute("href");
  expect(reportLink).toBeTruthy();
  const reportUrl = new URL(reportLink ?? "");
  expect(reportUrl.pathname).toBe(
    "/codetea-ping999/Global-AI-Activity-Atlas/issues/new",
  );
  expect(reportUrl.searchParams.get("body")).toContain(
    "Indexed item: openalex / W200",
  );
  expect(reportUrl.searchParams.get("body")).toContain(
    "Suggested item: github / 4321",
  );
  await expect
    .poll(() => page.evaluate(() => document.documentElement.scrollWidth))
    .toBe(320);

  await page.goto("/en/details/repository?id=4321&q=bert");
  await expect(
    page.getByRole("heading", { name: "atlas-example/bert" }),
  ).toBeVisible();
  await expect(
    page.getByRole("region", { name: "Related artifacts" }),
  ).toHaveCount(0);
  await page.goto("/en/details/model?id=model%3Aatlas-example%2Fbert&q=bert");
  await expect(
    page.getByRole("heading", { name: "atlas-example/bert-model" }),
  ).toBeVisible();
  await expect(
    page.getByText("Related artifacts are temporarily unavailable."),
  ).toBeVisible();
  expect(errors).toEqual([]);
});
