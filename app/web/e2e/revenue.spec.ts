import { expect, test } from "@playwright/test";
import { transactionResponse } from "./transaction-fixtures";

test("revenue selector updates monthly, daily and hourly buckets in the background", async ({
  page,
}, testInfo) => {
  await page.clock.install();
  let release!: () => void;
  let hold: Promise<void> | undefined;
  const requested: string[] = [];
  const errors: string[] = [];
  page.on("pageerror", (error) => errors.push(error.message));
  page.on("console", (message) => {
    if (message.type() === "error") errors.push(message.text());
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
    if (url.pathname.endsWith("/products"))
      return route.fulfill({ json: { items: [] } });
    if (url.pathname.endsWith("/transactions"))
      return route.fulfill({ json: transactionResponse([], url) });
    if (url.pathname.endsWith("/overview")) {
      const period = url.searchParams.get("period") ?? "7days";
      requested.push(period);
      if (period === "12months") await hold;
      const count = period === "12months" ? 12 : period === "24hours" ? 24 : 7;
      return route.fulfill({
        json: {
          admin_id: 999,
          shop_name: "Revenue test",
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
          chart: {
            period,
            points: Array.from({ length: count }, (_, index) => ({
              key: `${period}-${index}`,
              label: period === "24hours" ? `${index}:00` : `${index + 1}/11`,
              revenue: period === "24hours" ? 0 : 1000,
              orders: 1,
            })),
          },
        },
      });
    }
    throw new Error(`Unexpected request ${url.pathname}`);
  });
  await page.goto("/admin/overview");
  const chart = page.locator(".revenue-panel");
  const select = page.getByRole("combobox", {
    name: "Khoảng thời gian doanh thu",
  });
  await expect(select).toHaveText("7 Ngày");
  await select.click();
  await expect(page.getByRole("listbox")).toBeVisible();
  await expect(
    page.getByRole("option", { name: "7 Ngày", exact: true }),
  ).toHaveAttribute("aria-selected", "true");
  const triggerBox = await select.boundingBox();
  expect(triggerBox!.width).toBeGreaterThanOrEqual(120);
  expect(triggerBox!.width).toBeLessThanOrEqual(140);
  await page.screenshot({
    path: testInfo.outputPath("revenue-period-menu.png"),
    fullPage: true,
  });
  await select.press("Escape");
  await expect(page.getByRole("listbox")).toHaveCount(0);
  await expect(select).toBeFocused();
  await select.click();
  await page
    .getByRole("heading", { name: "Doanh thu cửa hàng", exact: true })
    .click();
  await expect(page.getByRole("listbox")).toHaveCount(0);
  await expect(chart.locator(".revenue-column")).toHaveCount(7);
  await expect(chart.locator(".chart-total")).toContainText("7.000");
  hold = new Promise<void>((resolve) => {
    release = resolve;
  });
  const monthlyRequest = page.waitForRequest((request) =>
    request.url().includes("/overview?period=12months"),
  );
  await select.click();
  await page.getByRole("option", { name: "12 Tháng", exact: true }).click();
  await monthlyRequest;
  await expect(chart.locator(".revenue-column")).toHaveCount(7);
  await expect(chart.locator(".spinner, .loading")).toHaveCount(0);
  release();
  hold = undefined;
  await expect(chart).toHaveAttribute("data-period", "12months");
  await expect(chart.locator(".revenue-column")).toHaveCount(12);
  await expect(chart.locator(".chart-total")).toContainText("12.000");
  await select.focus();
  await select.press("ArrowDown");
  await select.press("End");
  await select.press("Enter");
  await expect(chart).toHaveAttribute("data-period", "24hours");
  await expect(chart.locator(".revenue-column")).toHaveCount(24);
  await expect(chart.locator(".chart-caption")).toContainText(
    "Chưa có doanh thu trong 24 giờ",
  );
  await page.clock.runFor(5000);
  expect(requested.at(-1)).toBe("24hours");
  await expect(select).toHaveText("24 Giờ");
  await page.getByRole("link", { name: "Sản phẩm", exact: true }).click();
  await page.getByRole("link", { name: "Tổng quan", exact: true }).click();
  await expect(select).toHaveText("24 Giờ");
  expect(
    await page.evaluate(
      () => document.documentElement.scrollWidth <= innerWidth,
    ),
  ).toBe(true);
  await page.screenshot({
    path: testInfo.outputPath("revenue-hours.png"),
    fullPage: true,
  });
  expect(errors).toEqual([]);
});
