import {
  paymentTransaction,
  transactionResponse,
} from "./transaction-fixtures";
import { expect, test } from "@playwright/test";

test("admin can manage products, import stock, reconcile payment exceptions and log out", async ({
  page,
}, testInfo) => {
  const errors: string[] = [];
  const productChanges: Record<string, unknown>[] = [];
  let deleteRequests = 0;
  await page.route("**/health", (route) =>
    route.fulfill({ json: { status: "ok" } }),
  );
  async function checkLayout() {
    expect(
      await page.evaluate(
        () => document.documentElement.scrollWidth <= window.innerWidth,
      ),
    ).toBeTruthy();
    expect(
      await page
        .locator(".table-wrap")
        .evaluateAll((elements) =>
          elements.every(
            (element) => element.scrollWidth <= element.clientWidth + 1,
          ),
        ),
    ).toBeTruthy();
  }
  page.on("pageerror", (error) => errors.push(error.message));
  let products = [
    {
      id: 1,
      name: "Hotmail · Full access",
      description: "Mail accounts",
      price: 25000,
      active: 1,
      stock: 240,
      format: "Email|Password",
      product_type: "email-hotmail",
    },
    {
      id: 2,
      name: "Facebook · Business",
      description: "",
      price: 120000,
      active: 1,
      stock: 48,
      format: "Username|Password",
      product_type: "social",
    },
    {
      id: 3,
      name: "Gmail · Recovery",
      description: "",
      price: 35000,
      active: 0,
      stock: 0,
      format: "Email|Password",
      product_type: "email-gmail",
    },
  ];
  let signedIn = false;
  let issueResolved = false;
  const topups = [
    {
      id: 1,
      reference: "NAP12345",
      user_id: 123456,
      amount: 200000,
      created_at: Math.floor(Date.now() / 1000),
      expires_at: Math.floor(Date.now() / 1000) + 3600,
    },
  ];
  await page.route("**/api/admin/**", async (route) => {
    const request = route.request(),
      url = new URL(request.url()),
      path = url.pathname.replace("/api/admin", "");
    if (path === "/auth/session")
      return route.fulfill({
        status: signedIn ? 200 : 401,
        json: signedIn ? { verified: true, role: "admin", admin_id: 999 } : {},
      });
    if (path === "/auth/logout") {
      signedIn = false;
      return route.fulfill({
        status: 204,
        headers: {
          "Set-Cookie":
            "bot_manager_session=; Max-Age=0; Path=/api/admin; HttpOnly; SameSite=Strict",
        },
      });
    }
    if (path === "/auth/verify") {
      if (request.headers()["authorization"] !== "Bearer test-admin-key")
        return route.fulfill({
          status: 403,
          json: { error: { message: "Tài khoản không có quyền quản trị." } },
        });
      signedIn = true;
      return route.fulfill({
        headers: {
          "Set-Cookie":
            "bot_manager_session=test-session; Max-Age=2592000; Path=/api/admin; HttpOnly; SameSite=Strict",
        },
        json: { verified: true, role: "admin", admin_id: 999 },
      });
    }
    if (!signedIn) return route.fulfill({ status: 401, json: {} });
    expect(request.headers()["authorization"]).toBeUndefined();
    expect(request.headers()["cookie"]).toContain(
      "bot_manager_session=test-session",
    );
    if (path === "/overview")
      return route.fulfill({
        json: {
          admin_id: 999,
          shop_name: "Social Account Store",
          stats: {
            products: products.length,
            active_products: 2,
            stock: 288,
            pending_topups: topups.length,
            payment_issues: issueResolved ? 0 : 1,
            users: 1284,
            orders: 426,
            revenue: 32450000,
          },
          daily: Array.from({ length: 7 }, (_, i) => {
            const d = new Date();
            d.setDate(d.getDate() - 6 + i);
            return {
              day: d.toLocaleDateString("en-CA", { timeZone: "Asia/Bangkok" }),
              revenue: [
                420000, 850000, 650000, 1200000, 950000, 1540000, 1840000,
              ][i],
              orders: i + 5,
            };
          }),
          settings: {
            environment: "development",
            api_base_url: "http://127.0.0.1:8000",
            pay2s_enabled: true,
            manual_topups_enabled: false,
            max_concurrent_orders: 1,
            order_max_export_mb: 40,
            inventory_import_max_mb: 12,
          },
        },
      });
    if (path === "/products" && request.method() === "GET")
      return route.fulfill({ json: { items: products } });
    if (path === "/products" && request.method() === "POST") {
      const product = { ...request.postDataJSON(), id: 4, active: 1, stock: 0 };
      products.push(product);
      return route.fulfill({ status: 201, json: product });
    }
    if (path === "/products/1" && request.method() === "PATCH") {
      const changes = request.postDataJSON();
      productChanges.push(changes);
      products = products.map((p) =>
        p.id === 1
          ? { ...p, ...changes, active: Number(changes.active ?? p.active) }
          : p,
      );
      return route.fulfill({ json: products[0] });
    }
    if (path === "/products/4" && request.method() === "DELETE") {
      deleteRequests++;
      if (deleteRequests === 1)
        return route.fulfill({
          status: 503,
          json: {
            error: { message: "Chưa thể xóa sản phẩm. Vui lòng thử lại." },
          },
        });
      products = products.filter((product) => product.id !== 4);
      return route.fulfill({ status: 204 });
    }
    if (path.endsWith("/inventory") && request.method() === "POST") {
      expect(new URL(request.url()).searchParams.get("notify")).toBe("always");
      expect(request.headers()["x-product-format"]).toBe("Email|Password");
      expect(request.postData()).toContain("mail@example.com|secret");
      products[0].stock += 1;
      return route.fulfill({ json: { added: 1, skipped: 0 } });
    }
    if (path.endsWith("/inventory") && request.method() === "GET") {
      return route.fulfill({
        status: 200,
        contentType: "text/plain; charset=utf-8",
        headers: {
          "content-disposition":
            "attachment; filename=\"kho-1.txt\"; filename*=UTF-8''Hotmail%20%C2%B7%20Full%20access-chua-ban.txt",
        },
        body: "mail@example.com|secret\n",
      });
    }
    if (path.endsWith("/inventory") && request.method() === "DELETE") {
      const deleted = products[0].stock;
      products[0].stock = 0;
      return route.fulfill({ json: { deleted } });
    }
    if (path === "/payment-issues/1/target") {
      expect(url.searchParams.get("reference")).toBe("NAP12345");
      return route.fulfill({
        json: {
          ...topups[0],
          full_name: "Demo Customer",
          username: "demo",
          status: "expired",
        },
      });
    }
    if (path === "/payment-issues/1/resolve") {
      expect(request.postDataJSON()).toEqual({
        action: "credit",
        reference: "NAP12345",
        note: "Checked bank statement",
      });
      issueResolved = true;
      return route.fulfill({ json: { id: 1, resolution: "credit" } });
    }
    if (path === "/transactions")
      return route.fulfill({
        json: transactionResponse(
          [
            paymentTransaction({
              id: 1,
              external_id: "PAY2S-1083",
              amount: 200000,
              topup_id: 1,
              reference: "NAP12345",
              reason: "topup_expired",
              content: "Payment NAP12345",
              resolution: issueResolved ? "credit" : null,
              note: issueResolved ? "Checked bank statement" : null,
              admin_id: issueResolved ? 999 : null,
              resolved_at: issueResolved ? Date.now() / 1000 : null,
              resolved_reference: issueResolved ? "NAP12345" : null,
              resolved_user_id: issueResolved ? 123456 : null,
            }),
          ],
          url,
        ),
      });
    return route.fulfill({ status: 404, json: {} });
  });
  await page.goto("/admin/");
  await expect(
    page.getByRole("heading", { name: "Bot Manager" }),
  ).toBeVisible();
  await page.getByLabel("API key").fill("wrong-key");
  await page.getByRole("button", { name: "Xác Minh" }).click();
  await expect(page.getByRole("alert")).toContainText("không có quyền");
  await page.getByLabel("API key").fill("test-admin-key");
  await page.getByRole("button", { name: "Xác Minh" }).click();
  await expect(
    page.getByRole("heading", { name: "Tổng quan", exact: true }),
  ).toBeVisible();
  await expect(
    page.getByText("Hotmail · Full access", { exact: true }),
  ).toBeVisible();
  expect(
    (await page.context().cookies()).find(
      (cookie) => cookie.name === "bot_manager_session",
    )?.httpOnly,
  ).toBe(true);
  expect(await page.evaluate(() => document.cookie)).not.toContain(
    "bot_manager_session",
  );
  await page.reload();
  await expect(
    page.getByText("Hotmail · Full access", { exact: true }),
  ).toBeVisible();
  await expect(page.getByLabel("API key", { exact: true })).toHaveCount(0);
  await page.screenshot({
    path: testInfo.outputPath("overview.png"),
    fullPage: true,
  });
  expect(
    await page.evaluate(
      () => document.documentElement.scrollWidth <= window.innerWidth,
    ),
  ).toBeTruthy();
  await page.getByRole("link", { name: "Sản phẩm", exact: true }).click();
  await checkLayout();
  if (page.viewportSize()!.width < 768) {
    const editButton = page.getByRole("button", {
      name: "Chỉnh sửa Hotmail · Full access",
      exact: true,
    });
    await editButton.scrollIntoViewIfNeeded();
    await expect(editButton).toBeInViewport();
    expect((await editButton.boundingBox())!.height).toBeGreaterThanOrEqual(44);
    await expect(
      page.getByRole("link", { name: "Cấu hình", exact: true }),
    ).toBeInViewport();
  }
  await page.getByLabel("Tìm sản phẩm").fill("does-not-exist");
  await expect(
    page.getByText("Không tìm thấy sản phẩm", { exact: true }),
  ).toBeVisible();
  await page.getByLabel("Tìm sản phẩm").fill("");
  await page
    .getByRole("button", { name: "Thêm sản phẩm", exact: true })
    .click();
  await page.getByLabel("Tên sản phẩm", { exact: true }).fill("New resource");
  await page.getByLabel("Giá bán (VNĐ)").fill("15000");
  await page.getByLabel("Định dạng TXT").fill("Email|Password");
  const dialog = page.getByRole("dialog");
  expect(
    await dialog.evaluate(
      (element) => element.scrollWidth <= element.clientWidth + 1,
    ),
  ).toBeTruthy();
  const createButton = page.getByRole("button", {
    name: "Tạo sản phẩm",
    exact: true,
  });
  await createButton.scrollIntoViewIfNeeded();
  await expect(createButton).toBeInViewport();
  await page.screenshot({ path: testInfo.outputPath("product-form.png") });
  await page.getByRole("button", { name: "Tạo sản phẩm", exact: true }).click();
  await expect(page.getByText("New resource", { exact: true })).toBeVisible();
  const productRow = page
    .getByRole("row")
    .filter({ hasText: "Hotmail · Full access" });
  if ((page.viewportSize()?.width ?? Infinity) <= 767) {
    const actions = productRow.locator(".row-actions");
    await expect(actions).toBeVisible();
    const layout = await actions.evaluate((element) => {
      const buttons = [...element.querySelectorAll("button")];
      const rows = new Set(buttons.map((button) => button.offsetTop));
      const labelsFit = buttons.every((button) => {
        const label = button.querySelector(".action-label")!;
        const range = document.createRange();
        range.selectNodeContents(label);
        return (
          range.getClientRects().length === 1 &&
          button.scrollWidth <= button.clientWidth + 1 &&
          button.getBoundingClientRect().height >= 44
        );
      });
      return { rows: rows.size, labelsFit };
    });
    expect(layout.rows).toBeGreaterThan(1);
    expect(layout.labelsFit).toBe(true);
  }
  await productRow
    .getByRole("button", { name: "Ẩn sản phẩm Hotmail · Full access" })
    .click();
  await expect(productRow.getByText("Đang ẩn")).toBeVisible();
  expect(productChanges.at(-1)).toEqual({ active: false });
  await page
    .getByRole("button", {
      name: "Chỉnh sửa Hotmail · Full access",
      exact: true,
    })
    .click();
  await expect(dialog.getByRole("checkbox")).toHaveCount(0);
  await page.getByLabel("Giá bán (VNĐ)").fill("30000");
  await page.getByRole("button", { name: "Lưu thay đổi", exact: true }).click();
  await expect(page.getByText("30.000", { exact: true })).toBeVisible();
  await expect(productRow.getByText("Đang ẩn")).toBeVisible();
  expect(productChanges.at(-1)).not.toHaveProperty("active");
  await productRow
    .getByRole("button", { name: "Hiện sản phẩm Hotmail · Full access" })
    .click();
  await expect(productRow.getByText("Đang bán")).toBeVisible();
  expect(productChanges.at(-1)).toEqual({ active: true });
  await page
    .getByRole("button", { name: "Xóa sản phẩm New resource", exact: true })
    .click();
  await expect(page.getByRole("dialog")).toContainText("New resource");
  await page.getByRole("button", { name: "Hủy", exact: true }).click();
  expect(deleteRequests).toBe(0);
  await expect(page.getByText("New resource", { exact: true })).toBeVisible();
  await page
    .getByRole("button", { name: "Xóa sản phẩm New resource", exact: true })
    .click();
  await page.getByRole("button", { name: "Xác nhận xóa", exact: true }).click();
  await expect(page.getByRole("dialog").getByRole("alert")).toContainText(
    "Chưa thể xóa",
  );
  await page.getByRole("button", { name: "Xác nhận xóa", exact: true }).click();
  await expect(page.getByRole("dialog")).toHaveCount(0);
  await expect(page.getByText("New resource", { exact: true })).toHaveCount(0);
  await expect(page.locator('.toast[role="status"]')).toContainText(
    "Đã xóa sản phẩm",
  );
  expect(deleteRequests).toBe(2);
  await checkLayout();
  await page.getByRole("link", { name: "Kho tài nguyên", exact: true }).click();
  await checkLayout();
  await page
    .getByRole("button", {
      name: "Nhập kho Hotmail · Full access",
      exact: true,
    })
    .click();
  await expect(dialog.getByText(/Tối đa 12 MB/)).toBeVisible();
  const productSelect = dialog.getByRole("combobox", { name: "Chọn sản phẩm" });
  await expect(productSelect).toContainText("Hotmail · Full access");
  await productSelect.click();
  const productList = dialog.getByRole("listbox", { name: "Chọn sản phẩm" });
  await expect(
    productList.getByRole("option", { selected: true }),
  ).toContainText("Hotmail · Full access");
  await productSelect.press("Escape");
  await expect(productList).toHaveCount(0);
  await expect(dialog).toBeVisible();
  await productSelect.click();
  await productList.getByRole("option", { selected: true }).click();
  await expect(productList).toHaveCount(0);
  const notify = dialog.getByRole("checkbox", {
    name: "Gửi thông báo nhập hàng",
  });
  await expect(notify).not.toBeChecked();
  const label = dialog.locator("label[for='import-notify'] span");
  const checkboxBox = (await notify.boundingBox())!;
  const labelBox = (await label.boundingBox())!;
  expect(labelBox.x - (checkboxBox.x + checkboxBox.width)).toBeCloseTo(10, 0);
  expect(labelBox.y + labelBox.height / 2).toBeCloseTo(
    checkboxBox.y + checkboxBox.height / 2,
    0,
  );
  await notify.click();
  await expect(notify).toBeChecked();
  await notify.click();
  await expect(notify).not.toBeChecked();
  await notify.click();
  await page.getByLabel("Chọn file TXT").setInputFiles({
    name: "stock.txt",
    mimeType: "text/plain",
    buffer: Buffer.from("mail@example.com|secret"),
  });
  await page.getByRole("button", { name: "Nhập vào kho", exact: true }).click();
  await expect(page.locator('.toast[role="status"]')).toContainText(
    "Đã nhập 1 tài khoản",
  );
  const downloaded = page.waitForEvent("download");
  await page
    .getByRole("button", {
      name: "Tải kho Hotmail · Full access",
      exact: true,
    })
    .click();
  expect((await downloaded).suggestedFilename()).toMatch(/chua-ban\.txt$/);
  await expect(page.locator('.toast[role="status"]')).toContainText("Đã tải");
  await page
    .getByRole("button", {
      name: "Xóa kho Hotmail · Full access",
      exact: true,
    })
    .click();
  await expect(page.getByRole("dialog")).toContainText("tài khoản chưa bán");
  await page
    .getByRole("button", { name: "Xác nhận xóa kho", exact: true })
    .click();
  await expect(page.getByRole("dialog")).toHaveCount(0);
  await expect(page.locator('.toast[role="status"]')).toContainText("Đã xóa");
  await expect(
    page.getByRole("button", {
      name: "Tải kho Hotmail · Full access",
      exact: true,
    }),
  ).toBeDisabled();
  await expect(
    page.getByRole("link", { name: "Nạp tiền", exact: true }),
  ).toHaveCount(0);
  await page.getByRole("link", { name: /Giao dịch/ }).click();
  await page.getByRole("button", { name: /^Cần đối soát/ }).click();
  await checkLayout();
  await page
    .getByRole("button", { name: "Đối soát PAY2S-1083", exact: true })
    .click();
  await page
    .getByRole("button", { name: "Kiểm tra mã nạp", exact: true })
    .click();
  await expect(page.getByRole("dialog")).toContainText("User 123456");
  await page.getByLabel("Ghi chú xử lý").fill("Checked bank statement");
  await page.getByRole("checkbox").check();
  await page.getByRole("button", { name: "Xác nhận cộng ví" }).click();
  await expect(
    page.getByText("Chưa có giao dịch trong nhóm này", { exact: true }),
  ).toBeVisible();
  await page.getByRole("button", { name: /^Thành công/ }).click();
  await checkLayout();
  await page
    .getByRole("button", { name: "Chi tiết PAY2S-1083", exact: true })
    .click();
  await expect(page.getByRole("dialog")).toContainText(
    "Checked bank statement",
  );
  await expect(page.getByRole("dialog")).toContainText("ID 999");
  await page
    .locator(".modal-footer")
    .getByRole("button", { name: "Đóng", exact: true })
    .click();
  await page.getByRole("link", { name: "Cấu hình", exact: true }).click();
  await checkLayout();
  await expect(page.getByText("12 MB", { exact: true })).toBeVisible();
  await page.getByRole("button", { name: "Đăng xuất", exact: true }).click();
  await expect(page.getByLabel("API key")).toHaveValue("");
  await page.reload();
  await expect(page.getByLabel("API key", { exact: true })).toBeVisible();
  expect(
    await page.evaluate(() => localStorage.length + sessionStorage.length),
  ).toBe(0);
  expect(errors).toEqual([]);
});
