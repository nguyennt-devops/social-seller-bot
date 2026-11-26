import { expect, test } from "@playwright/test";
import { transactionResponse } from "./transaction-fixtures";

test("bank settings save independently, persist on reload and fit the viewport", async ({
  page,
}, testInfo) => {
  let settings = {
    environment: "development",
    api_base_url: "http://localhost:8000",
    pay2s_enabled: true,
    manual_topups_enabled: false,
    bank_name: "ACB",
    bank_account: "",
    bank_owner: "",
    pay2s_gateway: "ACB",
    bank_topups_enabled: false,
    usdt_bep20_enabled: true,
    usdt_bep20_wallet: "0x" + "1".repeat(40),
    usdt_vnd_rate: 26000,
    max_concurrent_orders: 1,
    order_max_export_mb: 40,
    inventory_import_max_mb: 10,
  };
  const writes: unknown[] = [];
  const errors: string[] = [];
  page.on("pageerror", (error) => errors.push(error.message));
  await page.route("**/health", (route) =>
    route.fulfill({ json: { status: "ok" } }),
  );
  await page.route("**/api/admin/**", (route) => {
    const url = new URL(route.request().url());
    const path = url.pathname.replace("/api/admin", "");
    if (path === "/auth/session")
      return route.fulfill({
        json: { verified: true, role: "admin", admin_id: 999 },
      });
    if (path === "/products") return route.fulfill({ json: { items: [] } });
    if (path === "/transactions")
      return route.fulfill({ json: transactionResponse([], url) });
    if (path === "/overview")
      return route.fulfill({
        json: {
          admin_id: 999,
          shop_name: "Seller Bot",
          daily: [],
          settings,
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
    if (path === "/settings/bank" && route.request().method() === "PATCH") {
      const body = route.request().postDataJSON();
      writes.push(body);
      settings = { ...settings, ...body };
      return route.fulfill({ json: settings });
    }
    throw new Error(`Unexpected request: ${path}`);
  });
  await page.goto("/admin/settings");
  const panel = page.getByRole("region", { name: "Cấu hình nạp ngân hàng" });
  await expect(panel).toBeVisible();
  await panel.getByLabel("Tên ngân hàng", { exact: true }).fill("MB Bank");
  await panel.getByLabel("Mã ngân hàng / Pay2S", { exact: true }).fill("mb");
  await panel
    .getByLabel("Số tài khoản nhận", { exact: true })
    .fill("00123456789");
  await panel
    .getByLabel("Tên chủ tài khoản", { exact: true })
    .fill("NGUYEN VAN A");
  await panel.getByLabel("Cho phép nạp ngân hàng", { exact: false }).check();
  await expect(panel.locator(".bank-preview-account")).toHaveText(
    "00123456789",
  );
  await panel.getByRole("button", { name: "Lưu cấu hình ngân hàng" }).click();
  await expect.poll(() => writes.length).toBe(1);
  expect(writes[0]).toEqual({
    bank_name: "MB Bank",
    bank_account: "00123456789",
    bank_owner: "NGUYEN VAN A",
    pay2s_gateway: "MB",
    bank_topups_enabled: true,
  });
  await page.reload();
  await expect(
    panel.getByLabel("Số tài khoản nhận", { exact: true }),
  ).toHaveValue("00123456789");
  await expect(panel.getByText("Đang nhận nạp", { exact: true })).toBeVisible();
  expect(settings.usdt_vnd_rate).toBe(26000);
  expect(
    await page.evaluate(
      () => document.documentElement.scrollWidth <= window.innerWidth,
    ),
  ).toBeTruthy();
  await panel.screenshot({ path: testInfo.outputPath("bank-settings.png") });
  expect(errors).toEqual([]);
});

test("failed bank save keeps edits and shows a useful error", async ({
  page,
}) => {
  await page.route("**/health", (route) =>
    route.fulfill({ json: { status: "ok" } }),
  );
  await page.route("**/api/admin/**", (route) => {
    const url = new URL(route.request().url());
    const path = url.pathname.replace("/api/admin", "");
    if (path === "/auth/session")
      return route.fulfill({
        json: { verified: true, role: "admin", admin_id: 999 },
      });
    if (path === "/products") return route.fulfill({ json: { items: [] } });
    if (path === "/transactions")
      return route.fulfill({ json: transactionResponse([], url) });
    if (path === "/overview")
      return route.fulfill({
        json: {
          admin_id: 999,
          shop_name: "Seller Bot",
          daily: [],
          settings: {
            bank_name: "ACB",
            bank_account: "0012345",
            bank_owner: "SHOP",
            pay2s_gateway: "ACB",
            bank_topups_enabled: true,
          },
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
    if (path === "/settings/bank")
      return route.fulfill({
        status: 503,
        json: {
          error: { message: "Chưa lưu được cấu hình. Vui lòng thử lại." },
        },
      });
    throw new Error(`Unexpected request: ${path}`);
  });
  await page.goto("/admin/settings");
  const panel = page.getByRole("region", { name: "Cấu hình nạp ngân hàng" });
  await panel
    .getByLabel("Tên chủ tài khoản", { exact: true })
    .fill("NEW OWNER");
  await panel.getByRole("button", { name: "Lưu cấu hình ngân hàng" }).click();
  await expect(panel.getByRole("alert")).toContainText(
    "Chưa lưu được cấu hình",
  );
  await expect(
    panel.getByLabel("Tên chủ tài khoản", { exact: true }),
  ).toHaveValue("NEW OWNER");
  await expect(
    panel.getByRole("button", { name: "Lưu cấu hình ngân hàng" }),
  ).toBeEnabled();
});
