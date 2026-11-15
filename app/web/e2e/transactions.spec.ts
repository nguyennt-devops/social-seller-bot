import { expect, test } from "@playwright/test";
import {
  paymentTransaction,
  transactionResponse,
} from "./transaction-fixtures";
import type { Transaction } from "../src/types";

test("page size controls requests, page offsets, filters and background recovery", async ({
  page,
}, testInfo) => {
  await page.clock.install();
  let visibleCount = 205;
  let pendingResponse: Promise<void> | undefined;
  const items = Array.from({ length: 205 }, (_, index) =>
    paymentTransaction({
      id: index + 1,
      external_id: `PAGE-${index + 1}`,
      reference: `NAP${index + 1}`,
      amount: 25000,
    }),
  );
  await page.route("**/health", (route) =>
    route.fulfill({ json: { status: "ok" } }),
  );
  await page.route("**/api/admin/**", async (route) => {
    const url = new URL(route.request().url());
    if (url.pathname.endsWith("/auth/session"))
      return route.fulfill({
        json: { verified: true, role: "admin", admin_id: 999 },
      });
    if (url.pathname.endsWith("/transactions")) {
      await pendingResponse;
      return route.fulfill({
        json: transactionResponse(items.slice(0, visibleCount), url),
      });
    }
    if (url.pathname.endsWith("/products"))
      return route.fulfill({ json: { items: [] } });
    if (url.pathname.endsWith("/overview"))
      return route.fulfill({
        json: {
          admin_id: 999,
          shop_name: "Pagination test",
          daily: [],
          settings: {},
          stats: {
            products: 0,
            active_products: 0,
            stock: 0,
            pending_topups: 0,
            payment_issues: visibleCount,
            users: 1,
            orders: 0,
            revenue: 0,
          },
        },
      });
    throw new Error(`Unexpected request: ${url.pathname}`);
  });
  await page.goto("/admin/transactions");
  const selector = page.getByRole("combobox", { name: "Số kết quả mỗi trang" });
  async function selectPageSize(value: string) {
    await selector.click();
    await page.getByRole("option", { name: value, exact: true }).click();
  }
  const rows = page.locator(".transaction-table tbody tr");
  const pager = page.locator(".pager");
  const nextPage = page.getByRole("button", { name: "Tiếp", exact: true });
  const previousPage = page.getByRole("button", { name: "Trước", exact: true });
  await expect(rows).toHaveCount(20);
  await expect(selector).toHaveText("20");
  await selector.click();
  await expect(page.getByRole("listbox").getByRole("option")).toHaveText([
    "20",
    "50",
    "100",
    "200",
  ]);
  await expect(
    page.getByRole("option", { name: "20", exact: true }),
  ).toHaveAttribute("aria-selected", "true");
  await page.screenshot({ path: testInfo.outputPath("page-size-select.png") });
  await selector.press("Escape");
  await expect(page.getByRole("listbox")).toHaveCount(0);
  await expect(selector).toBeFocused();
  await nextPage.click();
  await expect(pager).toContainText("Trang 2 / 11");

  let releaseResponse!: () => void;
  pendingResponse = new Promise<void>((resolve) => {
    releaseResponse = resolve;
  });
  const sizeRequest = page.waitForRequest((request) => {
    const url = new URL(request.url());
    return (
      url.pathname.endsWith("/transactions") &&
      url.searchParams.get("limit") === "50" &&
      url.searchParams.get("offset") === "0"
    );
  });
  await selectPageSize("50");
  await sizeRequest;
  await expect(selector).toBeDisabled();
  await expect(rows).toHaveCount(20);
  await expect(pager).toContainText("Trang 2 / 11");
  releaseResponse();
  pendingResponse = undefined;

  for (const pageSize of [50, 100, 200]) {
    await selectPageSize(String(pageSize));
    await expect(selector).toHaveText(String(pageSize));
    await expect(selector).toBeEnabled();
    await expect(rows).toHaveCount(pageSize);
    await expect(pager).toContainText(`Trang 1 / ${Math.ceil(205 / pageSize)}`);
    await expect(previousPage).toBeDisabled();
    await nextPage.click();
    await expect(rows).toHaveCount(Math.min(pageSize, 205 - pageSize));
    await expect(pager).toContainText(`Trang 2 / ${Math.ceil(205 / pageSize)}`);
    await previousPage.click();
    await expect(rows).toHaveCount(pageSize);
  }

  await selectPageSize("50");
  await expect(rows).toHaveCount(50);
  for (let pageIndex = 1; pageIndex <= 4; pageIndex += 1) {
    await nextPage.click();
    await expect(pager).toContainText(`Trang ${pageIndex + 1} / 5`);
  }
  visibleCount = 22;
  await page.clock.runFor(5000);
  await expect(rows).toHaveCount(22);
  await expect(pager).toContainText("Trang 1 / 1");
  await expect(selector).toHaveText("50");
  await expect(previousPage).toBeDisabled();
  await expect(nextPage).toBeDisabled();

  await page.getByRole("button", { name: /^Thành công/ }).click();
  await expect(rows).toHaveCount(0);
  await expect(selector).toBeEnabled();
  await selectPageSize("200");
  await expect(selector).toHaveText("200");
  await expect(pager).not.toContainText("kết quả");
  await expect(pager).toContainText("Trang 1 / 1");
  expect(
    await page.evaluate(
      () => document.documentElement.scrollWidth <= window.innerWidth,
    ),
  ).toBe(true);
});

test("transaction ledger filters every status, searches customers, paginates and shows details", async ({
  page,
}, testInfo) => {
  const errors: string[] = [];
  let holdTransactions: Promise<void> | undefined;
  page.on("pageerror", (error) => errors.push(error.message));
  await page.clock.install();
  const statuses = [
    "success",
    "review",
    "expired",
    "pending",
    "closed",
  ] as const;
  const items: Transaction[] = Array.from({ length: 25 }, (_, i) => {
    const status = statuses[i % statuses.length];
    const row = paymentTransaction({
      id: i + 1,
      external_id: `PAY2S-${i + 1}`,
      amount: 25000,
      reference: `NAP${i + 1}`,
      topup_id: i + 1,
      reason: status === "review" ? "amount_mismatch" : "matched",
    });
    return {
      ...row,
      status,
      full_name: i === 0 ? "Nguyễn Hoàng Minh Anh" : `Customer ${i + 1}`,
      reason: status === "expired" ? "expired" : row.reason,
      kind: status === "expired" || status === "pending" ? "topup" : "receipt",
      payment:
        status === "expired" || status === "pending" ? null : row.payment,
      completed_at: status === "success" ? Date.now() / 1000 : null,
      expires_at: status === "expired" ? Date.now() / 1000 - 600 : null,
    };
  });
  await page.route("**/health", (route) =>
    route.fulfill({ json: { status: "ok" } }),
  );
  await page.route("**/api/admin/**", async (route) => {
    const url = new URL(route.request().url());
    if (url.pathname.endsWith("/auth/session"))
      return route.fulfill({
        json: { verified: true, role: "admin", admin_id: 999 },
      });
    if (url.pathname.endsWith("/transactions")) {
      await holdTransactions;
      return route.fulfill({ json: transactionResponse(items, url) });
    }
    if (url.pathname.endsWith("/overview"))
      return route.fulfill({
        json: {
          admin_id: 999,
          shop_name: "Test bot",
          stats: {
            products: 0,
            active_products: 0,
            stock: 0,
            pending_topups: 5,
            payment_issues: 5,
            users: 25,
            orders: 0,
            revenue: 0,
          },
          daily: [],
          settings: {},
        },
      });
    if (url.pathname.endsWith("/products"))
      return route.fulfill({ json: { items: [] } });
    throw new Error(`Unexpected request: ${url.pathname}`);
  });
  await page.goto("/admin/transactions");
  await expect(
    page.getByRole("heading", { name: "Giao dịch", exact: true }),
  ).toBeVisible();
  await expect(page.locator(".transaction-table tbody tr")).toHaveCount(20);
  await expect(page.locator(".transaction-metric").first()).toContainText(
    "125.000",
  );
  expect(
    await page.evaluate(
      () => document.documentElement.scrollWidth <= window.innerWidth,
    ),
  ).toBe(true);
  expect(
    await page
      .locator(".transaction-tabs")
      .evaluate(
        (el) => el.scrollWidth > 0 && el.clientWidth <= window.innerWidth,
      ),
  ).toBe(true);
  expect(
    await page
      .locator(".transaction-table")
      .evaluate((el) => el.scrollWidth <= el.clientWidth + 1),
  ).toBe(true);
  await page.screenshot({ path: testInfo.outputPath("transactions.png") });
  let releaseTransactions!: () => void;
  holdTransactions = new Promise<void>((resolve) => {
    releaseTransactions = resolve;
  });
  const nextPageRequest = page.waitForRequest((request) => {
    const url = new URL(request.url());
    return (
      url.pathname.endsWith("/transactions") &&
      url.searchParams.get("offset") === "20"
    );
  });
  await page.getByRole("button", { name: "Tiếp", exact: true }).click();
  await nextPageRequest;
  await expect(page.locator(".transaction-table tbody tr")).toHaveCount(20);
  await expect(page.locator(".pager")).toContainText("Trang 1 / 2");
  await expect(
    page.locator(".transaction-panel .spinner, .transaction-panel .loading"),
  ).toHaveCount(0);
  await expect(page.locator(".heading-actions .animate-spin")).toHaveCount(0);
  await expect(page.locator(".transaction-result-count")).toHaveText(
    "25 kết quả",
  );
  releaseTransactions();
  holdTransactions = undefined;
  await expect(page.locator(".transaction-table tbody tr")).toHaveCount(5);
  await expect(page.locator(".pager")).toContainText("Trang 2 / 2");
  holdTransactions = new Promise<void>((resolve) => {
    releaseTransactions = resolve;
  });
  const statusRequest = page.waitForRequest((request) => {
    const url = new URL(request.url());
    return (
      url.pathname.endsWith("/transactions") &&
      url.searchParams.get("status") === "success"
    );
  });
  await page.getByRole("button", { name: /^Thành công/ }).click();
  await statusRequest;
  await expect(page.locator(".transaction-table tbody tr")).toHaveCount(5);
  await expect(page.locator(".pager")).toContainText("Trang 2 / 2");
  await expect(
    page.locator(".transaction-panel .spinner, .transaction-panel .loading"),
  ).toHaveCount(0);
  await expect(page.locator(".heading-actions .animate-spin")).toHaveCount(0);
  releaseTransactions();
  holdTransactions = undefined;
  await expect(page.locator(".transaction-table tbody tr")).toHaveCount(5);
  await expect(
    page.getByRole("button", { name: "Trước", exact: true }),
  ).toBeDisabled();
  await expect(
    page.locator(".transaction-table .transaction-badge.success"),
  ).toHaveCount(5);
  await page
    .getByRole("button", { name: "Chi tiết PAY2S-1", exact: true })
    .click();
  await expect(page.getByRole("dialog")).toContainText("Nguyễn Hoàng Minh Anh");
  await expect(
    page.getByRole("dialog").getByRole("button", { name: "Xác nhận cộng ví" }),
  ).toHaveCount(0);
  await page
    .locator(".modal-footer")
    .getByRole("button", { name: "Đóng", exact: true })
    .click();
  await page.getByRole("button", { name: /^Hết hạn/ }).click();
  await expect(
    page.locator(".transaction-table .transaction-badge.expired"),
  ).toHaveCount(5);
  await page
    .getByRole("button", { name: "Chi tiết NAP3", exact: true })
    .click();
  await expect(page.getByRole("dialog")).toContainText(
    "Quá thời hạn thanh toán",
  );
  await page
    .locator(".modal-footer")
    .getByRole("button", { name: "Đóng", exact: true })
    .click();
  await page.getByRole("button", { name: /^Chờ thanh toán/ }).click();
  await expect(
    page.locator(".transaction-table .transaction-badge.pending"),
  ).toHaveCount(5);
  await page.getByRole("button", { name: /^Đã đóng/ }).click();
  await expect(
    page.locator(".transaction-table .transaction-badge.closed"),
  ).toHaveCount(5);
  await page.getByRole("button", { name: /^Cần đối soát/ }).click();
  await expect(
    page.locator(".transaction-table .transaction-badge.review"),
  ).toHaveCount(5);
  await expect(
    page
      .locator(".transaction-table")
      .getByRole("button", { name: /^Đối soát / }),
  ).toHaveCount(5);
  await page.getByRole("button", { name: /^Tất cả/ }).click();
  await page.getByLabel("Tìm giao dịch").fill("nguyen");
  await page.clock.runFor(350);
  await expect(page.locator(".transaction-table tbody tr")).toHaveCount(1);
  await page.clock.runFor(5000);
  await expect(page.getByLabel("Tìm giao dịch")).toHaveValue("nguyen");
  await expect(page.locator(".transaction-table tbody tr")).toHaveCount(1);
  await page.getByLabel("Tìm giao dịch").fill("not-found");
  await page.clock.runFor(350);
  await expect(
    page.getByText("Không tìm thấy giao dịch", { exact: true }),
  ).toBeVisible();
  await page
    .getByRole("button", { name: "Xóa tìm kiếm giao dịch", exact: true })
    .click();
  await page.clock.runFor(350);
  await expect(page.locator(".transaction-table tbody tr")).toHaveCount(20);
  expect(errors).toEqual([]);
});
