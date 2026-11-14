import { expect, test } from "@playwright/test";

test("server dot follows health checks, detects disconnection and recovers", async ({
  page,
}) => {
  let health: "ok" | "error" | "invalid" | "network-error" = "ok";
  let checks = 0;
  await page.clock.install();
  await page.route("**/health", async (route) => {
    checks++;
    if (health === "network-error") return route.abort("connectionrefused");
    return route.fulfill({
      status: health === "error" ? 503 : 200,
      json: { status: health === "ok" ? "ok" : "unavailable" },
    });
  });
  await page.route("**/api/admin/**", (route) => {
    const path = new URL(route.request().url()).pathname;
    if (path.endsWith("/auth/session"))
      return route.fulfill({ status: 401, json: {} });
    if (path.endsWith("/auth/logout")) return route.fulfill({ status: 204 });
    if (path.endsWith("/auth/verify"))
      return route.fulfill({
        json: { verified: true, role: "admin", admin_id: 999 },
      });
    if (path.endsWith("/overview"))
      return route.fulfill({
        json: {
          admin_id: 999,
          shop_name: "Test bot",
          daily: [],
          settings: {},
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
        },
      });
    return route.fulfill({ json: { items: [], has_more: false } });
  });
  await page.goto("/admin/");
  await page.getByLabel("API key", { exact: true }).fill("test-admin-key");
  await page.getByRole("button", { name: "Xác Minh" }).click();
  const dot = page.locator("header .server-status");
  await expect(dot).toHaveClass(/online/);
  await expect(dot).toContainText("Đang hoạt động");
  await expect(dot).toHaveAccessibleName("Server đang hoạt động");
  await expect(dot).toBeInViewport();
  for (const failure of ["error", "invalid", "network-error"] as const) {
    health = failure;
    await page.clock.runFor(10100);
    await expect(dot).toHaveClass(/offline/);
    await expect(dot).toHaveAccessibleName("Mất kết nối server");
  }
  health = "ok";
  await page.clock.runFor(10100);
  await expect(dot).toHaveClass(/online/);
  await page.evaluate(() => window.dispatchEvent(new Event("offline")));
  await expect(dot).toHaveClass(/offline/);
  await page.evaluate(() => window.dispatchEvent(new Event("online")));
  await expect(dot).toHaveClass(/online/);
  await page.getByRole("button", { name: "Đăng xuất", exact: true }).click();
  await expect(dot).toHaveCount(0);
  const previousChecks = checks;
  await page.clock.runFor(20100);
  expect(checks).toBe(previousChecks);
});
