import {
  paymentTransaction,
  transactionResponse,
} from "./transaction-fixtures";
import { expect, test, type Page } from "@playwright/test";

async function openExceptions(page: Page) {
  const state = {
    action: null as "credit" | "dismiss" | null,
    note: "",
    lookups: 0,
    conflict: false,
  };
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
    if (path === "/overview")
      return route.fulfill({
        json: {
          admin_id: 999,
          shop_name: "Auto bot",
          stats: {
            products: 0,
            active_products: 0,
            stock: 0,
            users: 1,
            orders: 0,
            revenue: 0,
            pending_topups: 50,
            payment_issues: state.action ? 0 : 1,
          },
          daily: [],
          settings: {},
        },
      });
    if (path === "/products") return route.fulfill({ json: { items: [] } });
    if (path === "/transactions")
      return route.fulfill({
        json: transactionResponse(
          [
            paymentTransaction({
              id: 1,
              external_id: "PAY2S-ERROR-1",
              amount: 25000,
              content: "Customer transfer <script>unsafe</script>",
              resolution: state.action,
              note: state.note,
              admin_id: state.action ? 999 : null,
              resolved_at: state.action ? Date.now() / 1000 : null,
            }),
          ],
          url,
        ),
      });
    if (path === "/payment-issues/1/target") {
      state.lookups += 1;
      const reference = url.searchParams.get("reference");
      if (reference !== "NAP123")
        return route.fulfill({
          status: 409,
          json: { error: { message: "Số tiền thực nhận chưa khớp yêu cầu." } },
        });
      return route.fulfill({
        json: {
          id: 1,
          user_id: 123,
          full_name: "Demo Customer",
          username: "demo",
          amount: 25000,
          reference,
          status: "expired",
          created_at: 0,
          expires_at: 0,
        },
      });
    }
    if (path === "/payment-issues/1/resolve") {
      if (state.conflict)
        return route.fulfill({
          status: 409,
          json: { error: { message: "Giao dịch đã được xử lý." } },
        });
      const body = route.request().postDataJSON();
      state.action = body.action;
      state.note = body.note;
      return route.fulfill({ json: { id: 1, resolution: state.action } });
    }
    throw new Error(`Unexpected request: ${path}`);
  });
  await page.goto("/admin/transactions");
  await expect(
    page.getByRole("heading", { name: "Giao dịch", exact: true }),
  ).toBeVisible();
  await expect(page.getByRole("navigation").getByRole("link")).toHaveCount(6);
  await page.getByRole("button", { name: /^Cần đối soát/ }).click();
  await page
    .getByRole("button", { name: "Đối soát PAY2S-ERROR-1", exact: true })
    .click();
  return state;
}

test("closing an exception requires confirmation and preserves a readable audit history", async ({
  page,
}, testInfo) => {
  const state = await openExceptions(page);
  const dialog = page.getByRole("dialog");
  await expect(dialog).toContainText(
    "Customer transfer <script>unsafe</script>",
  );
  await page.getByLabel("Hướng xử lý").selectOption("dismiss");
  const submit = page.getByRole("button", {
    name: "Xác nhận đóng giao dịch",
    exact: true,
  });
  await expect(submit).toBeDisabled();
  await page
    .getByLabel("Ghi chú xử lý")
    .fill("Verified duplicate transfer with customer");
  await expect(submit).toBeDisabled();
  await page.getByRole("checkbox").check();
  expect(
    await dialog.evaluate(
      (element) => element.scrollWidth <= element.clientWidth + 1,
    ),
  ).toBe(true);
  await submit.scrollIntoViewIfNeeded();
  await expect(submit).toBeInViewport();
  await page.screenshot({ path: testInfo.outputPath("payment-exception.png") });
  await submit.click();
  await expect(
    page.getByText("Chưa có giao dịch trong nhóm này", { exact: true }),
  ).toBeVisible();
  expect(state.action).toBe("dismiss");
  expect(state.lookups).toBe(0);
  await page.getByRole("button", { name: /^Đã đóng/ }).click();
  await page
    .getByRole("button", { name: "Chi tiết PAY2S-ERROR-1", exact: true })
    .click();
  await expect(dialog).toContainText("Đã đóng, không cộng ví");
  await expect(dialog).toContainText(
    "Verified duplicate transfer with customer",
  );
  await expect(dialog).toContainText("ID 999");
  await expect(
    dialog.getByRole("button", { name: "Xác nhận cộng ví" }),
  ).toHaveCount(0);
});

test("credit requires a matching request and rechecks conflicts at confirmation", async ({
  page,
}) => {
  const state = await openExceptions(page);
  const submit = page.getByRole("button", {
    name: "Xác nhận cộng ví",
    exact: true,
  });
  await page.getByLabel("Mã nạp của khách hàng").fill("WRONG-AMOUNT");
  await page
    .getByRole("button", { name: "Kiểm tra mã nạp", exact: true })
    .click();
  await expect(page.getByRole("alert")).toContainText("chưa khớp");
  await expect(submit).toBeDisabled();
  await page.getByLabel("Mã nạp của khách hàng").fill("NAP123");
  await page
    .getByRole("button", { name: "Kiểm tra mã nạp", exact: true })
    .click();
  await expect(page.getByRole("dialog")).toContainText("User 123");
  await page.getByLabel("Ghi chú xử lý").fill("Verified bank and customer");
  await page.getByRole("checkbox").check();
  await page.getByLabel("Mã nạp của khách hàng").fill("NAP124");
  await expect(submit).toBeDisabled();
  await page.getByLabel("Mã nạp của khách hàng").fill("NAP123");
  await page
    .getByRole("button", { name: "Kiểm tra mã nạp", exact: true })
    .click();
  await expect(page.getByRole("dialog")).toContainText("User 123");
  await page.getByRole("checkbox").check();
  state.conflict = true;
  await submit.click();
  await expect(page.getByRole("alert")).toHaveText("Giao dịch đã được xử lý.");
  await expect(page.getByRole("dialog")).toBeVisible();
  expect(state.action).toBe(null);
});
