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
    if (path === "/orders") {
      const items =
        url.searchParams.get("q") === "ORD-test"
          ? [
              {
                order_id: "ORD-20261127-TEST",
                product_id: 1,
                product_name: "Test product",
                quantity: 5,
                amount: 10000,
                user_id: 2,
                full_name: "Test customer",
                username: "customer",
                created_at: 1795700000,
                delivered_at: 1795700010,
                format: "Email|Password",
                original_order_id: null,
                warranty_remaining: 5,
              },
            ]
          : [];
      return route.fulfill({
        json: { items, total: items.length, has_more: false },
      });
    }
    if (path === "/orders/ORD-20261127-TEST/warranty") {
      expect(route.request().method()).toBe("POST");
      expect(route.request().postDataJSON()).toMatchObject({ quantity: 2 });
      return route.fulfill({
        json: { order_id: "ORD-20261127-WRNT", delivered: true },
      });
    }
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
    ["orders", "Đơn hàng"],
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

  await page.goto("/admin/orders");
  const search = page.getByRole("searchbox", { name: "Tìm đơn hàng" });
  const submit = page.getByRole("button", { name: "Tìm", exact: true });
  await expect(search).toBeVisible();
  const field = await search.locator("..").boundingBox();
  const button = await submit.boundingBox();
  expect(field).not.toBeNull();
  expect(button).not.toBeNull();
  expect(button!.x - (field!.x + field!.width)).toBeCloseTo(8, 0);
  expect(button!.y).toBeCloseTo(field!.y, 0);
  await search.fill("ORD-test");
  const request = page.waitForRequest((request) => {
    const url = new URL(request.url());
    return (
      url.pathname === "/api/admin/orders" &&
      url.searchParams.get("q") === "ORD-test"
    );
  });
  await submit.click();
  await request;
  await page
    .getByRole("button", { name: "Chi tiết ORD-20261127-TEST" })
    .click();
  const dialog = page.getByRole("dialog");
  await expect(dialog).toContainText("Test customer");
  await dialog.getByRole("button", { name: "Đóng", exact: true }).click();
  await page
    .getByRole("button", { name: "Bảo hành ORD-20261127-TEST" })
    .click();
  await dialog.getByLabel("Số tài khoản bảo hành").fill("2");
  await dialog.getByRole("button", { name: "Tạo và gửi đơn bảo hành" }).click();
  await expect(
    page.getByRole("status").filter({ hasText: "ORD-20261127-WRNT" }),
  ).toBeVisible();
});
