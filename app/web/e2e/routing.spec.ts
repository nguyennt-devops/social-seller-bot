import { expect, test } from "@playwright/test";
import { transactionResponse } from "./transaction-fixtures";

test("path routes support direct entry, refresh, history and legacy bookmarks", async ({
  page,
  context,
}) => {
  const errors: string[] = [];
  page.on("pageerror", (error) => errors.push(error.message));
  await context.route("**/health", (route) =>
    route.fulfill({ json: { status: "ok" } }),
  );
  await context.route("**/api/admin/**", (route) => {
    const url = new URL(route.request().url());
    const path = url.pathname.replace("/api/admin", "");
    if (path === "/auth/session")
      return route.fulfill({
        json: { verified: true, role: "admin", admin_id: 999 },
      });
    if (path === "/products") return route.fulfill({ json: { items: [] } });
    if (path === "/announcements")
      return route.fulfill({ json: { items: [], audience: 0 } });
    if (path === "/transactions")
      return route.fulfill({ json: transactionResponse([], url) });
    if (path === "/overview")
      return route.fulfill({
        json: {
          admin_id: 999,
          shop_name: "Routing test",
          daily: [],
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
          settings: {},
        },
      });
    throw new Error(`Unexpected request: ${path}`);
  });
  const views = [
    ["overview", "Tổng quan"],
    ["products", "Sản phẩm"],
    ["inventory", "Kho tài nguyên"],
    ["transactions", "Giao dịch"],
    ["announcements", "Thông báo"],
    ["settings", "Cấu hình"],
  ] as const;
  for (const [view, label] of views) {
    await page.goto(`/admin/${view}`);
    await expect(
      page.getByRole("heading", { name: label, exact: true }),
    ).toBeVisible();
    await expect(
      page.getByRole("link", { name: label, exact: true }),
    ).toHaveAttribute("href", `/admin/${view}`);
    await page.reload();
    await expect(
      page.getByRole("heading", { name: label, exact: true }),
    ).toBeVisible();
    await expect(page).toHaveURL(new RegExp(`/admin/${view}$`));
  }
  await page.goto("/admin/overview");
  const documents: string[] = [];
  page.on("request", (request) => {
    if (request.isNavigationRequest()) documents.push(request.url());
  });
  await page.getByRole("link", { name: "Sản phẩm", exact: true }).click();
  await expect(page).toHaveURL(/\/admin\/products$/);
  await page.getByRole("link", { name: "Kho tài nguyên", exact: true }).click();
  await expect(page).toHaveURL(/\/admin\/inventory$/);
  await page.goBack();
  await expect(page).toHaveURL(/\/admin\/products$/);
  await expect(
    page.getByRole("heading", { name: "Sản phẩm", exact: true }),
  ).toBeVisible();
  await page.goForward();
  await expect(
    page.getByRole("heading", { name: "Kho tài nguyên", exact: true }),
  ).toBeVisible();
  expect(documents).toEqual([]);
  for (const [oldPath, newPath] of [
    ["/admin", "overview"],
    ["/admin/", "overview"],
    ["/admin#products", "products"],
    ["/admin/#overview", "overview"],
    ["/admin/#topups", "transactions"],
    ["/admin#issues", "transactions"],
  ]) {
    await page.goto(oldPath);
    await expect(page).toHaveURL(new RegExp(`/admin/${newPath}$`));
  }
  expect(errors).toEqual([]);
});
