import {
  paymentTransaction,
  transactionResponse,
} from "./transaction-fixtures";
import { expect, test, type Page } from "@playwright/test";

async function mockStore(page: Page) {
  const state = {
    stock: 12,
    users: 10,
    issues: 0,
    requests: 0,
    status: 200,
    format: "Email|Password",
    importFormat: "",
    holdProducts: undefined as Promise<void> | undefined,
  };
  await page.clock.install();
  await page.route("**/health", (route) =>
    route.fulfill({ json: { status: "ok" } }),
  );
  await page.route("**/api/admin/**", async (route) => {
    const url = new URL(route.request().url());
    const path = url.pathname.replace("/api/admin", "");
    if (path === "/auth/session")
      return route.fulfill({
        json: { verified: true, role: "admin", admin_id: 999 },
      });
    state.requests += 1;
    if (state.status !== 200)
      return route.fulfill({
        status: state.status,
        json: { error: { message: "Máy chủ tạm thời không khả dụng." } },
      });
    if (path === "/overview")
      return route.fulfill({
        json: {
          admin_id: 999,
          shop_name: "Realtime test",
          stats: {
            products: 1,
            active_products: 1,
            stock: state.stock,
            users: state.users,
            orders: 0,
            revenue: 0,
            pending_topups: 30,
            payment_issues: state.issues,
          },
          daily: [],
          settings: {},
        },
      });
    if (path === "/products") {
      await state.holdProducts;
      return route.fulfill({
        json: {
          items: [
            {
              id: 1,
              name: "Demo Mail",
              description: "",
              price: 25000,
              active: 1,
              stock: state.stock,
              format: state.format,
              product_type: "email",
            },
          ],
        },
      });
    }
    if (path === "/products/1/inventory") {
      if (route.request().method() !== "POST")
        throw new Error(
          `Unexpected request: ${path} ${route.request().method()}`,
        );
      state.importFormat = route.request().headers()["x-product-format"];
      return route.fulfill({
        status: 409,
        json: { error: { message: "Định dạng sản phẩm đã thay đổi." } },
      });
    }
    if (path === "/transactions")
      return route.fulfill({
        json: transactionResponse(
          Array.from({ length: state.issues }, (_, i) =>
            paymentTransaction({
              id: i + 1,
              external_id: i === 0 ? "PAY2S-LIVE" : `PAY2S-${i + 1}`,
              amount: 50000,
              reference: `NAP${i + 1}`,
              reason: "amount_mismatch",
            }),
          ),
          url,
        ),
      });
    throw new Error(`Unexpected request: ${path}`);
  });
  await page.goto("/admin/products");
  await expect(page.getByText("Demo Mail", { exact: true })).toBeVisible();
  await expect(
    page.getByRole("button", { name: "Làm mới", exact: true }),
  ).toBeEnabled();
  return state;
}

const stockCell = (page: Page) => page.locator('td[data-label="Tồn kho"]');

test("background changes preserve the selected import file and its original format", async ({
  page,
}) => {
  const state = await mockStore(page);
  await page.getByRole("link", { name: "Kho tài nguyên", exact: true }).click();
  await page
    .getByRole("button", { name: "Nhập kho Demo Mail", exact: true })
    .click();
  await page.getByLabel("Chọn file TXT").setInputFiles({
    name: "demo.txt",
    mimeType: "text/plain",
    buffer: Buffer.from("mail@example.com|demo-password"),
  });
  state.stock = 20;
  state.format = "Password|Email";
  await page.clock.runFor(5000);
  await expect(stockCell(page)).toContainText("20");
  await expect(page.getByRole("dialog").locator(".format-box code")).toHaveText(
    "Email|Password",
  );
  await expect(page.getByRole("dialog").locator(".file-info")).toContainText(
    "demo.txt",
  );
  await page.getByRole("button", { name: "Nhập vào kho", exact: true }).click();
  await expect(page.getByRole("alert")).toHaveText(
    "Định dạng sản phẩm đã thay đổi.",
  );
  expect(state.importFormat).toBe("Email|Password");
});

test("background updates reach all views and preserve search and form drafts", async ({
  page,
}) => {
  const state = await mockStore(page);
  await page.getByLabel("Tìm sản phẩm").fill("Demo");
  await page
    .getByRole("button", { name: "Chỉnh sửa Demo Mail", exact: true })
    .click();
  await page.getByLabel("Giá bán (VNĐ)").fill("37000");
  await page.getByLabel("Định dạng TXT").fill("Email|Password|TwoFA");
  state.stock = 42;
  state.users = 123;
  state.issues = 1;
  await page.clock.runFor(5000);
  await expect(stockCell(page)).toHaveText("42");
  await expect(page.getByRole("dialog")).toBeVisible();
  await expect(page.getByLabel("Giá bán (VNĐ)")).toHaveValue("37000");
  await expect(page.getByLabel("Định dạng TXT")).toHaveValue(
    "Email|Password|TwoFA",
  );
  await page.getByRole("button", { name: "Hủy", exact: true }).click();
  await expect(page.getByLabel("Tìm sản phẩm")).toHaveValue("Demo");
  await page.getByRole("link", { name: /Giao dịch/ }).click();
  await expect(page.getByText("NAP1", { exact: true })).toBeVisible();
  await expect(page.getByText("PAY2S-LIVE", { exact: true })).toBeVisible();
  await page.getByRole("link", { name: "Tổng quan", exact: true }).click();
  await expect(
    page
      .locator(".stat-card")
      .filter({ hasText: "Khách hàng" })
      .locator(".stat-value"),
  ).toHaveText("123");
});

test("failed background loads keep old data and retry automatically", async ({
  page,
}) => {
  const state = await mockStore(page);
  state.status = 503;
  await page.clock.runFor(5000);
  await expect(page.getByRole("alert")).toBeVisible();
  await expect(stockCell(page)).toHaveText("12");
  state.status = 200;
  state.stock = 99;
  await page.clock.runFor(5000);
  await expect(stockCell(page)).toHaveText("99");
  await expect(page.getByRole("alert")).toHaveCount(0);
});

test("hidden and offline pages pause loads and refresh immediately on return", async ({
  page,
}) => {
  const state = await mockStore(page);
  await page.evaluate(() => {
    Object.defineProperty(document, "hidden", {
      configurable: true,
      value: true,
    });
    document.dispatchEvent(new Event("visibilitychange"));
  });
  const before = state.requests;
  await page.clock.runFor(20000);
  expect(state.requests).toBe(before);
  state.stock = 33;
  await page.evaluate(() => {
    Object.defineProperty(document, "hidden", {
      configurable: true,
      value: false,
    });
    document.dispatchEvent(new Event("visibilitychange"));
  });
  await expect(stockCell(page)).toHaveText("33");
  await page.evaluate(() => {
    Object.defineProperty(navigator, "onLine", {
      configurable: true,
      value: false,
    });
    window.dispatchEvent(new Event("offline"));
  });
  const offline = state.requests;
  await page.clock.runFor(20000);
  expect(state.requests).toBe(offline);
  await expect(stockCell(page)).toHaveText("33");
  state.stock = 34;
  await page.evaluate(() => {
    Object.defineProperty(navigator, "onLine", {
      configurable: true,
      value: true,
    });
    window.dispatchEvent(new Event("online"));
  });
  await expect(stockCell(page)).toHaveText("34");
  await expect(page.getByRole("alert")).toHaveCount(0);
});

test("slow background requests do not overlap or block controls", async ({
  page,
}) => {
  const state = await mockStore(page);
  let release!: () => void;
  state.holdProducts = new Promise<void>((resolve) => {
    release = resolve;
  });
  const before = state.requests;
  await page.clock.runFor(5000);
  await expect.poll(() => state.requests).toBe(before + 3);
  await expect(
    page.getByRole("button", { name: "Làm mới", exact: true }),
  ).toBeEnabled();
  await page.clock.runFor(20000);
  expect(state.requests).toBe(before + 3);
  state.stock = 55;
  release();
  await expect(stockCell(page)).toHaveText("55");
  await page.clock.runFor(5000);
  await expect.poll(() => state.requests).toBe(before + 6);
});

test("background sync closes the manager when admin access is revoked", async ({
  page,
}) => {
  const state = await mockStore(page);
  state.status = 401;
  await page.clock.runFor(5000);
  await expect(page.getByLabel("API key", { exact: true })).toBeVisible();
  await expect(page.getByRole("navigation")).toHaveCount(0);
  const before = state.requests;
  await page.clock.runFor(30000);
  expect(state.requests).toBe(before);
});

test("sync returns from an empty exceptions page after another admin handles requests", async ({
  page,
}) => {
  const state = await mockStore(page);
  state.issues = 21;
  await page.clock.runFor(5000);
  await page.getByRole("link", { name: /Giao dịch/ }).click();
  await page.getByRole("button", { name: "Tiếp", exact: true }).click();
  await expect(page.getByText("NAP21", { exact: true })).toBeVisible();
  state.issues = 1;
  await page.clock.runFor(5000);
  await expect(page.getByText("NAP1", { exact: true })).toBeVisible();
  await expect(
    page.getByRole("button", { name: "Trước", exact: true }),
  ).toBeDisabled();
});
