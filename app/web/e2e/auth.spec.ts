import { expect, test } from "@playwright/test";

test("Bot Manager blocks access until verified and removes access on rejection", async ({
  page,
}, testInfo) => {
  let protectedRequests = 0;
  await page.route("**/health", (route) =>
    route.fulfill({ json: { status: "ok" } }),
  );
  let revoked = false;
  let signedIn = false;
  let releaseVerify: (() => void) | undefined;
  const verification = new Promise<void>((resolve) => {
    releaseVerify = resolve;
  });
  await page.route("**/api/admin/**", async (route) => {
    const path = new URL(route.request().url()).pathname;
    const key = route.request().headers()["authorization"];
    if (path.endsWith("/auth/session"))
      return route.fulfill({
        status: signedIn && !revoked ? 200 : 401,
        json:
          signedIn && !revoked
            ? { verified: true, role: "admin", admin_id: 999 }
            : {},
      });
    if (path.endsWith("/auth/verify")) {
      if (key === "Bearer customer-key")
        return route.fulfill({
          status: 403,
          json: { error: { message: "Tài khoản không có quyền quản trị." } },
        });
      if (key === "Bearer unverified-key")
        return route.fulfill({
          json: { verified: false, role: "admin", admin_id: 999 },
        });
      if (key === "Bearer wrong-role")
        return route.fulfill({
          json: { verified: true, role: "customer", admin_id: 999 },
        });
      if (key === "Bearer unavailable-server")
        return route.fulfill({ status: 503, json: {} });
      if (key !== "Bearer admin-key")
        return route.fulfill({
          status: 401,
          json: { error: { message: "API key không hợp lệ." } },
        });
      await verification;
      signedIn = true;
      return route.fulfill({
        headers: {
          "Set-Cookie":
            "bot_manager_session=test-session; Path=/api/admin; HttpOnly; SameSite=Strict",
        },
        json: { verified: true, role: "admin", admin_id: 999 },
      });
    }
    protectedRequests++;
    if (revoked)
      return route.fulfill({
        status: 403,
        json: { error: { message: "Quyền quản trị đã bị thu hồi." } },
      });
    if (path.endsWith("/overview"))
      return route.fulfill({
        json: {
          admin_id: 999,
          shop_name: "Test bot",
          stats: {
            products: 0,
            active_products: 0,
            stock: 0,
            pending_topups: 0,
            payment_issues: 0,
            users: 0,
            orders: 0,
            revenue: 0,
          },
          daily: [],
          settings: {},
        },
      });
    return route.fulfill({ json: { items: [], has_more: false } });
  });

  await page.goto("/admin/#products");
  await expect(
    page.getByRole("heading", { name: "Bot Manager", exact: true }),
  ).toBeVisible();
  await expect(page.getByRole("navigation")).toHaveCount(0);
  await expect(
    page.getByRole("button", { name: "Xác Minh" }),
  ).toBeDisabled();
  await page.screenshot({
    path: testInfo.outputPath("bot-manager-auth.png"),
    fullPage: true,
  });
  for (const key of [
    "wrong-key",
    "customer-key",
    "unverified-key",
    "wrong-role",
    "unavailable-server",
  ]) {
    await page.getByLabel("API key").fill(key);
    await page.getByRole("button", { name: "Xác Minh" }).click();
    await expect(page.getByRole("alert")).toContainText("Truy cập bị chặn");
    await expect(page.getByRole("navigation")).toHaveCount(0);
    await expect(page.getByLabel("API key")).toHaveValue("");
    expect(protectedRequests).toBe(0);
  }
  await page.getByLabel("API key").fill("admin-key");
  await page.getByRole("button", { name: "Xác Minh" }).click();
  await expect(
    page.getByRole("button", { name: "Đang xác minh" }),
  ).toBeDisabled();
  await expect(page.getByRole("navigation")).toHaveCount(0);
  expect(protectedRequests).toBe(0);
  releaseVerify!();
  await expect(
    page.getByRole("heading", { name: "Sản phẩm", exact: true }),
  ).toBeVisible();
  await expect(
    page.getByText("Chưa có sản phẩm", { exact: true }),
  ).toBeVisible();
  expect(protectedRequests).toBeGreaterThan(0);
  revoked = true;
  await page.getByRole("button", { name: "Làm mới", exact: true }).click();
  await expect(
    page.getByRole("heading", { name: "Bot Manager", exact: true }),
  ).toBeVisible();
  await expect(page.getByRole("navigation")).toHaveCount(0);
  expect(
    await page.evaluate(() => localStorage.length + sessionStorage.length),
  ).toBe(0);
});
