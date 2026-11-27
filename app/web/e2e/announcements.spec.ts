import { expect, test, type Page } from "@playwright/test";
import { transactionResponse } from "./transaction-fixtures";
import type { Announcement } from "../src/types";

const image = {
  name: "update.png",
  mimeType: "image/png",
  buffer: Buffer.from(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII=",
    "base64",
  ),
};

async function mockAnnouncements(page: Page, demoMode = false) {
  const state = {
    items: [] as Announcement[],
    requests: [] as Record<string, unknown>[],
    failNext: false,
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
    if (path === "/overview")
      return route.fulfill({
        json: {
          admin_id: 999,
          shop_name: "Store",
          demo_mode: demoMode,
          daily: [],
          settings: {},
          stats: {
            products: 0,
            active_products: 0,
            stock: 0,
            pending_topups: 0,
            payment_issues: 0,
            users: 3,
            orders: 0,
            revenue: 0,
          },
        },
      });
    if (path === "/products") return route.fulfill({ json: { items: [] } });
    if (path === "/transactions")
      return route.fulfill({ json: transactionResponse([], url) });
    if (path === "/announcements") {
      if (route.request().method() === "GET")
        return route.fulfill({ json: { items: state.items, audience: 3 } });
      const body = route.request().postDataJSON();
      state.requests.push(body);
      if (state.failNext) {
        state.failNext = false;
        return route.fulfill({
          status: 503,
          json: { error: { message: "Máy chủ tạm lỗi, vui lòng thử lại." } },
        });
      }
      const created: Announcement = {
        id: state.items.length + 1,
        text: body.text,
        bold_ranges: body.bold_ranges,
        has_image: !!body.image_data_url,
        created_at: Date.now() / 1000,
        created_by: 999,
        total: 3,
        pending: 3,
        sent: 0,
        skipped: 0,
      };
      state.items.unshift(created);
      return route.fulfill({ status: 202, json: created });
    }
    throw new Error(`Unexpected request: ${path}`);
  });
  await page.goto("/admin/announcements");
  await expect(
    page.getByRole("heading", { name: "Thông báo", exact: true }),
  ).toBeVisible();
  await expect(
    page.getByText("3 Khách hàng nhận thông báo", { exact: true }),
  ).toBeVisible();
  return state;
}

test("admin composes text, photos and combined announcements with previews and live progress", async ({
  page,
}, testInfo) => {
  const errors: string[] = [];
  page.on("pageerror", (error) => errors.push(error.message));
  const state = await mockAnnouncements(page);
  const content = page.getByLabel("Nội dung", { exact: true });
  const send = page.getByRole("button", { name: "Gửi thông báo", exact: true });
  await expect(send).toBeDisabled();
  await content.fill("Cập nhật dịch vụ\nThông tin mới dành cho khách hàng.");
  await expect(page.locator(".announcement-preview-text")).toHaveText(
    "Cập nhật dịch vụ\nThông tin mới dành cho khách hàng.",
  );
  await page.clock.runFor(5000);
  await expect(content).toHaveValue(
    "Cập nhật dịch vụ\nThông tin mới dành cho khách hàng.",
  );
  await send.click();
  await expect(page.locator(".announcement-success")).toContainText(
    "Đã xếp lịch gửi thông báo đến 3 khách hàng.",
  );
  await expect(content).toHaveValue("");
  expect(state.requests[0].image_data_url).toBeNull();
  state.items[0] = { ...state.items[0], pending: 0, sent: 2, skipped: 1 };
  await page.clock.runFor(5000);
  await expect(page.locator(".announcement-history")).toContainText(
    "2 / 3 đã gửi",
  );
  await expect(page.locator(".announcement-history")).toContainText("Hoàn tất");

  await page.getByLabel("Ảnh đính kèm", { exact: false }).setInputFiles(image);
  await expect(page.getByAltText("Ảnh xem trước thông báo")).toBeVisible();
  await send.click();
  await expect(page.getByAltText("Ảnh xem trước thông báo")).toHaveCount(0);
  expect(state.requests[1].text).toBe("");
  expect(state.requests[1].image_data_url).toMatch(/^data:image\/png;base64,/);

  await content.fill(
    "Bản cập nhật hôm nay\n\nNội dung thông báo được gửi kèm ảnh đến toàn bộ khách hàng.",
  );
  await page.getByLabel("Ảnh đính kèm", { exact: false }).setInputFiles(image);
  expect(
    await page.evaluate(
      () => document.documentElement.scrollWidth <= innerWidth,
    ),
  ).toBe(true);
  await page.screenshot({
    path: testInfo.outputPath("announcements-compose.png"),
    fullPage: true,
  });
  await send.click();
  await expect(content).toHaveValue("");
  expect(state.requests[2].text).toContain("Bản cập nhật hôm nay");
  expect(state.requests[2].image_data_url).toBeTruthy();
  expect(errors).toEqual([]);
});

test("selected text and rich clipboard bold appear in preview and sent history", async ({
  page,
}) => {
  const state = await mockAnnouncements(page);
  const editor = page.getByLabel("Nội dung", { exact: true });
  await editor.fill("🛒 Tin mới ");
  await editor.evaluate((element: HTMLTextAreaElement) =>
    element.setSelectionRange(3, 10),
  );
  await page.getByRole("button", { name: "In đậm", exact: true }).click();
  const preview = page.locator(".announcement-preview-text");
  await expect(preview.locator("strong")).toHaveText(["Tin mới"]);
  await editor.evaluate((element: HTMLTextAreaElement) => {
    element.setSelectionRange(element.value.length, element.value.length);
    const clipboardData = new DataTransfer();
    clipboardData.setData(
      "text/html",
      '<span style="font-weight: 700">Ưu đãi</span><script>ignored</script>',
    );
    element.dispatchEvent(
      new ClipboardEvent("paste", {
        bubbles: true,
        cancelable: true,
        clipboardData,
      }),
    );
  });
  await expect(preview.locator("strong")).toHaveText(["Tin mới", "Ưu đãi"]);
  await page
    .getByRole("button", { name: "Gửi thông báo", exact: true })
    .click();
  await expect(page.locator(".announcement-history p strong")).toHaveText([
    "Tin mới",
    "Ưu đãi",
  ]);
  expect(state.requests[0]).toMatchObject({
    text: "🛒 Tin mới Ưu đãi",
    bold_ranges: [
      [3, 10],
      [11, 17],
    ],
  });
});

test("send failures preserve the draft and request identity while invalid images are rejected", async ({
  page,
}) => {
  const state = await mockAnnouncements(page);
  const content = page.getByLabel("Nội dung", { exact: true });
  const fileInput = page.getByLabel("Ảnh đính kèm", { exact: false });
  await fileInput.setInputFiles({
    name: "invalid.txt",
    mimeType: "text/plain",
    buffer: Buffer.from("invalid"),
  });
  await expect(page.getByRole("alert")).toContainText(
    "Chọn ảnh JPG, PNG hoặc WebP",
  );
  await fileInput.setInputFiles(image);
  await content.fill("Giữ nguyên nội dung nếu gửi lỗi");
  state.failNext = true;
  await page
    .getByRole("button", { name: "Gửi thông báo", exact: true })
    .click();
  await expect(page.getByRole("alert")).toContainText("Máy chủ tạm lỗi");
  await expect(content).toHaveValue("Giữ nguyên nội dung nếu gửi lỗi");
  await expect(page.getByAltText("Ảnh xem trước thông báo")).toBeVisible();
  await page
    .getByRole("button", { name: "Gửi thông báo", exact: true })
    .click();
  await expect(content).toHaveValue("");
  expect(state.requests[0].request_id).toBe(state.requests[1].request_id);
  expect(state.requests[0].image_data_url).toBe(
    state.requests[1].image_data_url,
  );
});

test("demo announcements allow previews without submitting real broadcasts", async ({
  page,
}) => {
  const state = await mockAnnouncements(page, true);
  await page.getByLabel("Nội dung", { exact: true }).fill("Xem trước bản demo");
  await page.getByLabel("Ảnh đính kèm", { exact: false }).setInputFiles(image);
  await expect(page.locator(".announcement-preview-text")).toHaveText(
    "Xem trước bản demo",
  );
  await expect(
    page.getByRole("button", { name: "Gửi thông báo", exact: true }),
  ).toBeDisabled();
  expect(state.requests).toHaveLength(0);
});
