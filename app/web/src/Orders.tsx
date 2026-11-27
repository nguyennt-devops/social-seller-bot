import { useEffect, useState } from "react";
import { Search } from "lucide-react";
import { Empty, Pager, Skeleton } from "./components/common";
import { Modal } from "./components/Modal";
import {
  formatMoney,
  formatNumber,
  formatTimestamp,
  getErrorMessage,
} from "./formatting";
import { ApiError } from "./api";
import type { request } from "./api";

const statuses = {
  all: "Tất cả",
  delivered: "Đã giao",
  undelivered: "Chưa ghi nhận giao",
};

type Order = {
  order_id: string;
  product_id: number;
  product_name: string;
  quantity: number;
  amount: number;
  user_id: number;
  full_name: string;
  username: string;
  created_at: number;
  delivered_at: number | null;
  format: string;
  original_order_id: string | null;
  warranty_remaining: number;
};

type OrderPage = { items: Order[]; total: number; has_more: boolean };
type WarrantyResult = { order_id: string; delivered: boolean };

export default function Orders({
  api,
  refreshVersion,
  demoMode,
}: {
  api: typeof request;
  refreshVersion: number;
  demoMode: boolean;
}) {
  const [search, setSearch] = useState("");
  const [query, setQuery] = useState("");
  const [status, setStatus] = useState<keyof typeof statuses>("all");
  const [offset, setOffset] = useState(0);
  const [pageSize, setPageSize] = useState(20);
  const [page, setPage] = useState<OrderPage>();
  const [selected, setSelected] = useState<Order>();
  const [warranty, setWarranty] = useState<{
    order: Order;
    requestId: string;
  }>();
  const [warrantyBusy, setWarrantyBusy] = useState(false);
  const [warrantyError, setWarrantyError] = useState("");
  const [warrantyNotice, setWarrantyNotice] = useState("");
  const [warrantyResult, setWarrantyResult] = useState<WarrantyResult>();
  const [submittedQuantity, setSubmittedQuantity] = useState<number>();
  const [version, setVersion] = useState(0);
  const [busy, setBusy] = useState(true);
  const [error, setError] = useState("");

  useEffect(() => {
    const controller = new AbortController();
    setBusy(true);
    setError("");
    const parameters = new URLSearchParams({
      q: query,
      status,
      offset: String(offset),
      limit: String(pageSize),
    });
    api<OrderPage>(`/orders?${parameters}`, { signal: controller.signal })
      .then((result) => {
        if (!controller.signal.aborted) setPage(result);
      })
      .catch((failure: unknown) => {
        if (!controller.signal.aborted) setError(getErrorMessage(failure));
      })
      .finally(() => {
        if (!controller.signal.aborted) setBusy(false);
      });
    return () => controller.abort();
  }, [api, offset, pageSize, query, status, refreshVersion, version]);

  async function submitWarranty(path: string, body?: string) {
    setWarrantyBusy(true);
    setWarrantyError("");
    try {
      const result = await api<WarrantyResult>(path, { method: "POST", body });
      setWarrantyResult(result);
      setWarrantyNotice(
        result.delivered
          ? `Đã gửi đơn bảo hành ${result.order_id} qua Telegram.`
          : `Đã tạo đơn ${result.order_id}. Telegram chưa xác nhận giao hàng.`,
      );
      setVersion((current) => current + 1);
      if (result.delivered) {
        setWarranty(undefined);
        setSelected(undefined);
      }
    } catch (failure) {
      setWarrantyError(getErrorMessage(failure));
      if (
        failure instanceof ApiError &&
        [
          "warranty_quantity",
          "out_of_stock",
          "invalid_inventory",
          "invalid_request",
        ].includes(failure.code ?? "")
      ) {
        setSubmittedQuantity(undefined);
      }
    } finally {
      setWarrantyBusy(false);
    }
  }

  return (
    <section className="panel" aria-label="Danh sách đơn hàng" aria-busy={busy}>
      {warrantyNotice && !selected && !warranty && (
        <p className="notice" role="status">
          {warrantyNotice}
        </p>
      )}
      <div className="transaction-filters">
        <div
          className="transaction-tabs"
          role="group"
          aria-label="Trạng thái đơn hàng"
        >
          {(Object.keys(statuses) as (keyof typeof statuses)[]).map((key) => (
            <button
              key={key}
              className={status === key ? "selected" : ""}
              aria-pressed={status === key}
              onClick={() => {
                setStatus(key);
                setOffset(0);
              }}
            >
              {statuses[key]}
            </button>
          ))}
        </div>
        <form
          className="transaction-search-row"
          onSubmit={(event) => {
            event.preventDefault();
            setQuery(search.trim());
            setOffset(0);
          }}
        >
          <div className="order-search-controls">
            <div className="search-field">
              <Search size={17} aria-hidden="true" />
              <input
                type="search"
                aria-label="Tìm đơn hàng"
                placeholder="Mã đơn, khách hàng hoặc sản phẩm…"
                value={search}
                maxLength={100}
                onChange={(event) => setSearch(event.target.value)}
              />
            </div>
            <button className="button secondary" type="submit">
              Tìm
            </button>
          </div>
          {page && !busy && !error && (
            <span className="transaction-result-count">
              {formatNumber(page.total)} đơn
            </span>
          )}
        </form>
      </div>
      {error ? (
        <p className="error-text" role="alert">
          {error}
        </p>
      ) : busy ? (
        <Skeleton />
      ) : !page?.items.length ? (
        <Empty
          title="Không tìm thấy đơn hàng"
          description="Thử thay đổi bộ lọc hoặc từ khóa tìm kiếm."
        />
      ) : (
        <div className="table-wrap transaction-table order-table">
          <table>
            <thead>
              <tr>
                <th>Mã đơn</th>
                <th>Khách hàng</th>
                <th>Sản phẩm</th>
                <th>Tổng tiền</th>
                <th>Trạng thái</th>
                <th>Ngày mua</th>
                <th>Thao tác</th>
              </tr>
            </thead>
            <tbody>
              {page.items.map((order) => (
                <tr key={order.order_id}>
                  <td data-label="Mã đơn">
                    <strong className="transaction-reference">
                      {order.order_id}
                    </strong>
                    {order.original_order_id && (
                      <small className="transaction-secondary">
                        Bảo hành {order.original_order_id}
                      </small>
                    )}
                  </td>
                  <td data-label="Khách hàng">
                    <strong>{order.full_name || `ID ${order.user_id}`}</strong>
                    <small className="transaction-secondary">
                      {order.username
                        ? `@${order.username}`
                        : `ID ${order.user_id}`}
                    </small>
                  </td>
                  <td data-label="Sản phẩm">
                    {order.product_name}
                    <small className="transaction-secondary">
                      Số lượng {formatNumber(order.quantity)}
                    </small>
                  </td>
                  <td data-label="Tổng tiền">
                    <strong>{formatMoney(order.amount)} ₫</strong>
                  </td>
                  <td data-label="Trạng thái">
                    <span
                      className={order.delivered_at ? "pill" : "pill warning"}
                    >
                      {order.delivered_at
                        ? statuses.delivered
                        : statuses.undelivered}
                    </span>
                  </td>
                  <td data-label="Ngày mua">
                    {formatTimestamp(order.created_at)}
                  </td>
                  <td data-label="Thao tác">
                    <div className="order-actions">
                      <button
                        className="button secondary"
                        aria-label={`Chi tiết ${order.order_id}`}
                        onClick={() => {
                          setWarrantyError("");
                          setWarrantyResult(undefined);
                          setSelected(order);
                        }}
                      >
                        Chi tiết
                      </button>
                      {!order.original_order_id && (
                        <button
                          className="button secondary"
                          aria-label={`Bảo hành ${order.order_id}`}
                          disabled={demoMode || !order.warranty_remaining}
                          onClick={() => {
                            setWarrantyNotice("");
                            setWarrantyError("");
                            setWarrantyResult(undefined);
                            setSubmittedQuantity(undefined);
                            setWarranty({
                              order,
                              requestId: crypto.randomUUID(),
                            });
                          }}
                        >
                          Bảo hành
                        </button>
                      )}
                    </div>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      {page && !error && (
        <Pager
          offset={offset}
          pageSize={pageSize}
          more={page.has_more}
          total={page.total}
          busy={busy}
          changePageSize={(size) => {
            setPageSize(size);
            setOffset(0);
          }}
          change={setOffset}
        />
      )}
      {selected && (
        <Modal
          title={selected.order_id}
          kicker="Chi tiết đơn hàng"
          close={() => setSelected(undefined)}
          busy={warrantyBusy}
        >
          <div className="settings-list">
            {[
              [
                "Khách hàng",
                [
                  selected.full_name,
                  selected.username && `@${selected.username}`,
                  `ID ${selected.user_id}`,
                ]
                  .filter(Boolean)
                  .join(" · "),
              ],
              [
                "Sản phẩm",
                `${selected.product_name} · #${selected.product_id}`,
              ],
              ["Số lượng", formatNumber(selected.quantity)],
              ["Tổng tiền", `${formatMoney(selected.amount)} ₫`],
              ["Ngày mua", formatTimestamp(selected.created_at)],
              selected.original_order_id
                ? ["Đơn mua gốc", selected.original_order_id]
                : [
                    "Còn có thể bảo hành",
                    formatNumber(selected.warranty_remaining),
                  ],
              [
                "Giao hàng",
                selected.delivered_at
                  ? formatTimestamp(selected.delivered_at)
                  : statuses.undelivered,
              ],
            ].map(([label, value]) => (
              <div className="settings-row" key={label}>
                <span>{label}</span>
                <strong>{value}</strong>
              </div>
            ))}
          </div>
          <div className="format-box">
            <span>Định dạng TXT</span>
            <code className="break-all">{selected.format}</code>
          </div>
          {warrantyError && (
            <p className="error-text" role="alert">
              {warrantyError}
            </p>
          )}
          {warrantyResult && <p role="status">{warrantyNotice}</p>}
          {selected.original_order_id &&
            !selected.delivered_at &&
            !demoMode && (
              <div className="modal-footer">
                <button
                  className="button primary"
                  disabled={warrantyBusy}
                  onClick={() =>
                    void submitWarranty(
                      `/orders/${selected.order_id}/warranty/retry`,
                    )
                  }
                >
                  Gửi lại đơn bảo hành
                </button>
              </div>
            )}
        </Modal>
      )}
      {warranty && (
        <Modal
          title="Bảo hành đơn hàng"
          kicker={warranty.order.order_id}
          close={() => setWarranty(undefined)}
          busy={warrantyBusy}
        >
          <form
            onSubmit={(event) => {
              event.preventDefault();
              if (warrantyBusy) return;
              if (warrantyResult) {
                void submitWarranty(
                  `/orders/${warrantyResult.order_id}/warranty/retry`,
                );
                return;
              }
              const quantity =
                submittedQuantity ??
                Number(new FormData(event.currentTarget).get("quantity"));
              setSubmittedQuantity(quantity);
              void submitWarranty(
                `/orders/${warranty.order.order_id}/warranty`,
                JSON.stringify({
                  quantity,
                  request_id: warranty.requestId,
                }),
              );
            }}
          >
            <label htmlFor="warranty-quantity">Số tài khoản bảo hành</label>
            <input
              id="warranty-quantity"
              name="quantity"
              type="number"
              min={1}
              max={warranty.order.warranty_remaining}
              defaultValue={1}
              required
              readOnly={submittedQuantity !== undefined}
            />
            <p className="field-help">
              Gửi đơn thay thế miễn phí qua Telegram cho{" "}
              {warranty.order.full_name || `ID ${warranty.order.user_id}`}.
            </p>
            {warrantyResult && <p role="status">{warrantyNotice}</p>}
            {warrantyError && (
              <p className="error-text" role="alert">
                {warrantyError}
              </p>
            )}
            <div className="modal-footer">
              <button
                type="button"
                className="button secondary"
                disabled={warrantyBusy}
                onClick={() => setWarranty(undefined)}
              >
                Đóng
              </button>
              <button className="button primary" disabled={warrantyBusy}>
                {warrantyResult
                  ? "Gửi lại đơn bảo hành"
                  : "Tạo và gửi đơn bảo hành"}
              </button>
            </div>
          </form>
        </Modal>
      )}
    </section>
  );
}
