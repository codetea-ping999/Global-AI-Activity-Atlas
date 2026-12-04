import { expect, test } from "@playwright/test";

test("profile is private by default and the owner can publish, withdraw and delete it", async ({
  page,
}) => {
  await page.setViewportSize({ width: 320, height: 720 });
  await page.goto("/ja");
  await page.getByRole("link", { name: "プロフィール", exact: true }).click();
  await expect(
    page.getByRole("heading", { name: "開発者プロフィール" }),
  ).toBeVisible();
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBe(
    320,
  );
  await page.getByRole("button", { name: "GitHub でログイン" }).click();
  await expect(page).toHaveURL("/ja/profile");

  const visibility = page.getByRole("checkbox", {
    name: "公開一覧にプロフィールを掲載する",
  });
  const contact = page.getByRole("checkbox", {
    name: "公開時に自分の GitHub プロフィールへのリンクを表示する",
  });
  const save = page.getByRole("button", { name: "プロフィールを保存" });
  const directory = page.getByRole("region", { name: "公開プロフィール一覧" });
  const listing = directory.getByRole("heading", { name: "Atlas Tester" });
  await expect(visibility).not.toBeChecked();
  await page.getByRole("textbox", { name: "表示名" }).fill("Atlas Tester");
  await page
    .getByRole("textbox", { name: "スキル", exact: true })
    .fill("Python\nReact");
  await page
    .getByRole("combobox", { name: "協業の受付状況" })
    .selectOption("open");

  await save.click();
  await expect(
    page.getByText("保存しました。プロフィールは非公開です。"),
  ).toBeVisible();
  await expect(listing).toHaveCount(0);

  await visibility.check();
  await contact.check();
  await save.click();
  await expect(listing).toBeVisible();
  await expect(directory.getByText("Python, React")).toBeVisible();
  await expect(
    directory.getByRole("link", { name: "GitHub プロフィール" }),
  ).toHaveAttribute("href", "https://github.com/atlas-example");

  await visibility.uncheck();
  await save.click();
  await expect(listing).toHaveCount(0);
  await page.getByRole("button", { name: "ログアウト" }).click();
  await expect(page.getByText("ログアウトしました。")).toBeVisible();

  await page.getByRole("link", { name: "English" }).click();
  await page.getByRole("button", { name: "Sign in with GitHub" }).click();
  await expect(page.getByRole("textbox", { name: "Display name" })).toHaveValue(
    "Atlas Tester",
  );
  page.once("dialog", (dialog) => dialog.accept());
  await page.getByRole("button", { name: "Delete my account" }).click();
  await expect(page.getByText("Account and profile deleted.")).toBeVisible();
  await expect(
    page.getByRole("button", { name: "Sign in with GitHub" }),
  ).toBeVisible();
});

test("a signed-in user can report another public profile", async ({ page }) => {
  await page.goto("/ja/profile");
  const other = page.getByRole("listitem").filter({
    has: page.getByRole("heading", { name: "Other Developer" }),
  });
  await expect(
    page.getByRole("link", {
      name: "公開プロフィールを通報するにはログインしてください",
    }),
  ).toBeVisible();
  await expect(other.getByText("プロフィールを通報")).toHaveCount(0);

  await page.getByRole("button", { name: "GitHub でログイン" }).click();
  await other.getByText("プロフィールを通報").click();
  await other
    .getByRole("combobox", { name: "通報理由" })
    .selectOption("impersonation");
  await other.getByRole("button", { name: "通報を送信" }).click();
  await expect(other.getByRole("status")).toHaveText("通報を受け付けました。");
});

test("repository links show evidence and the owner can request and withdraw a review", async ({
  page,
}) => {
  await page.goto("/en/profile");
  const directory = page.getByRole("region", { name: "Public directory" });
  await expect(
    directory.getByRole("link", { name: "sample/public-work" }),
  ).toHaveAttribute("href", "https://github.com/sample/public-work");
  await expect(directory.getByText("2026-11-30")).toBeVisible();
  await page.getByRole("button", { name: "Sign in with GitHub" }).click();
  await page
    .getByRole("textbox", { name: "Display name" })
    .fill("Claim Tester");
  await page.getByRole("button", { name: "Save profile" }).click();
  const claims = page.getByRole("region", { name: "Link a GitHub repository" });
  await claims
    .getByRole("textbox", { name: "GitHub repository" })
    .fill("atlas-example/atlas");
  await claims.getByRole("button", { name: "Request review" }).click();
  await expect(claims.getByRole("status")).toHaveText(
    "Repository claim submitted for review.",
  );
  await expect(claims.getByText("Awaiting review")).toBeVisible();
  await expect(
    directory.getByRole("link", { name: "atlas-example/atlas" }),
  ).toHaveCount(0);
  await claims
    .getByRole("button", {
      name: "Withdraw link request (atlas-example/atlas)",
    })
    .click();
  await expect(
    claims.getByText("atlas-example/atlas", { exact: true }),
  ).toHaveCount(0);
  await expect(claims.getByRole("status")).toHaveText(
    "Repository claim withdrawn.",
  );
});
