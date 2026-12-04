import { useEffect, useState } from "react";
import {
  CreditCard,
  Search,
  ShoppingBag,
  Users,
  Wallet,
  X,
} from "lucide-react";
import { Empty, Pager, Skeleton } from "../components/Common";
import { Modal } from "../components/Modal";
import {
  formatMoney,
  formatNumber,
  formatTimestamp,
  getErrorMessage,
} from "../lib/formatters";
import type { request } from "../lib/apiClient";
import type {
  Customer,
  CustomerDetail,
  CustomersData,
  CustomerSegment,
} from "../lib/types";
import "../styles/customers.css";

const segmentLabels: Record<CustomerSegment, string> = {
  all: "Tất cả",
  has_balance: "Có số dư",
  buyers: "Đã mua hàng",
};

const topupStatusLabels: Record<string, string> = {
  approved: "Thành công",
  pending: "Chờ thanh toán",
  expired: "Hết hạn",
  rejected: "Từ chối",
};

export default function Customers({
  api,
  refreshVersion,
  onBalanceAdjusted,
}: {
  api: typeof request;
  refreshVersion: number;
  onBalanceAdjusted: (message: string) => void;
}) {
  const [segment, setSegment] = useState<CustomerSegment>("all");
  const [search, setSearch] = useState("");
  const [query, setQuery] = useState("");
  const [offset, setOffset] = useState(0);
  const [pageSize, setPageSize] = useState(20);
  const [data, setData] = useState<CustomersData>();
  const [busy, setBusy] = useState(true);
  const [error, setError] = useState("");
  const [localVersion, setLocalVersion] = useState(0);
  const [selectedId, setSelectedId] = useState<number>();

  useEffect(() => {
    if (search.trim() === query) return;
    const timer = window.setTimeout(() => {
      setQuery(search.trim());
      setOffset(0);
    }, 300);
    return () => window.clearTimeout(timer);
  }, [search, query]);

  useEffect(() => {
    let disposed = false;
    setBusy(true);
    setError("");
    const params = new URLSearchParams({
      segment,
      q: query,
      offset: String(offset),
      limit: String(pageSize),
    });
    api<CustomersData>(`/customers?${params}`)
      .then((result) => {
        if (!disposed) setData(result);
      })
      .catch((failure: unknown) => {
        if (!disposed) setError(getErrorMessage(failure));
      })
      .finally(() => {
        if (!disposed) setBusy(false);
      });
    return () => {
      disposed = true;
    };
  }, [api, segment, query, offset, pageSize, refreshVersion, localVersion]);

  if (!data && busy) {
    return (
      <div role="status" aria-label="Đang tải danh sách khách hàng">
        <Skeleton lines={5} />
      </div>
    );
  }

  if (!data && error) {
    return (
      <div className="error-banner" role="alert">
        {error}
      </div>
    );
  }

  if (!data) return null;

  const metrics = [
    {
      label: "Tổng khách hàng",
      value: formatNumber(data.summary.total),
      note: "Đã tương tác với bot",
      icon: Users,
      tone: "success",
    },
    {
      label: "Đã mua hàng",
      value: formatNumber(data.summary.buyers),
      note: "Khách đã phát sinh đơn",
      icon: ShoppingBag,
      tone: "success",
    },
    {
      label: "Tổng số dư ví",
      value: formatMoney(data.summary.total_balance),
      note: `${formatNumber(data.summary.has_balance)} khách còn số dư`,
      icon: Wallet,
      tone: "review",
    },
    {
      label: "Tổng chi tiêu",
      value: formatMoney(data.summary.total_spent),
      note: `Đã nạp ${formatMoney(data.summary.total_topup)}`,
      icon: CreditCard,
      tone: "success",
    },
  ];

  const segmentCounts: Record<CustomerSegment, number> = {
    all: data.summary.total,
    has_balance: data.summary.has_balance,
    buyers: data.summary.buyers,
  };

  return (
    <div className="transactions-page">
      {error && (
        <div className="error-banner" role="alert">
          {error}
        </div>
      )}
      <div className="transaction-metrics">
        {metrics.map(({ label, value, note, icon: Icon, tone }) => (
          <section className="panel transaction-metric" key={label}>
            <div>
              <span>{label}</span>
              <Icon className={tone} size={18} />
            </div>
            <strong>{value}</strong>
            <small>{note}</small>
          </section>
        ))}
      </div>
      <section
        className="panel transaction-panel"
        aria-label="Danh sách khách hàng"
        aria-busy={busy}
      >
        <div className="panel-header">
          <div>
            <h2>Danh sách khách hàng</h2>
            <p>Tra cứu thông tin, số dư ví, lịch sử mua và điều chỉnh số dư.</p>
          </div>
          <span className="small-chip">
            {formatNumber(data.summary.total)} khách hàng
          </span>
        </div>
        <div className="transaction-filters">
          <div
            className="transaction-tabs"
            role="group"
            aria-label="Nhóm khách hàng"
          >
            {(Object.keys(segmentLabels) as CustomerSegment[]).map((key) => (
              <button
                key={key}
                aria-pressed={segment === key}
                className={segment === key ? "selected" : ""}
                onClick={() => {
                  setSegment(key);
                  setOffset(0);
                }}
              >
                {segmentLabels[key]}
                <span>{formatNumber(segmentCounts[key])}</span>
              </button>
            ))}
          </div>
          <div className="transaction-search-row">
            <div className="search-field">
              <Search size={17} />
              <input
                aria-label="Tìm khách hàng"
                placeholder="Tìm theo Telegram ID, @username hoặc tên…"
                value={search}
                maxLength={100}
                onChange={(event) => setSearch(event.target.value)}
              />
              {search && (
                <button
                  className="transaction-clear"
                  aria-label="Xóa tìm kiếm khách hàng"
                  onClick={() => setSearch("")}
                >
                  <X size={15} />
                </button>
              )}
            </div>
            <span className="transaction-result-count">
              {formatNumber(data.total)} kết quả
            </span>
          </div>
        </div>
        {data.items.length ? (
          <div className="table-wrap transaction-table">
            <table>
              <thead>
                <tr>
                  <th>Khách hàng</th>
                  <th>Số dư ví</th>
                  <th>Tổng nạp / Chi tiêu</th>
                  <th>Đơn hàng</th>
                  <th>Tham gia</th>
                  <th>Thao tác</th>
                </tr>
              </thead>
              <tbody>
                {data.items.map((customer: Customer) => (
                  <tr key={customer.user_id}>
                    <td data-label="Khách hàng">
                      <strong className="transaction-customer">
                        {customer.full_name || `Khách hàng ${customer.user_id}`}
                        {customer.is_admin && (
                          <>
                            {" "}
                            <span className="pill">Admin</span>
                          </>
                        )}
                      </strong>
                      <small className="transaction-secondary">
                        ID {customer.user_id}
                        {customer.username ? ` · @${customer.username}` : ""}
                      </small>
                    </td>
                    <td data-label="Số dư ví">
                      <strong
                        className={`transaction-amount ${customer.balance > 0 ? "success" : ""}`}
                      >
                        {formatMoney(customer.balance)}
                      </strong>
                      <small className="transaction-secondary">
                        Ngôn ngữ: {customer.language.toUpperCase()}
                      </small>
                    </td>
                    <td data-label="Tổng nạp / Chi tiêu">
                      <strong>{formatMoney(customer.total_topup)}</strong>
                      <small className="transaction-secondary">
                        Đã chi: {formatMoney(customer.total_spent)}
                      </small>
                    </td>
                    <td data-label="Đơn hàng">
                      <strong>{formatNumber(customer.orders_count)}</strong>
                      <small className="transaction-secondary">đơn đã mua</small>
                    </td>
                    <td data-label="Tham gia">
                      <span>{formatTimestamp(customer.created_at)}</span>
                    </td>
                    <td data-label="Thao tác">
                      <button
                        className="button secondary"
                        aria-label={`Chi tiết khách hàng ${customer.user_id}`}
                        onClick={() => setSelectedId(customer.user_id)}
                      >
                        Chi tiết
                      </button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        ) : (
          <Empty
            title={
              query
                ? "Không tìm thấy khách hàng phù hợp"
                : "Chưa có khách hàng trong nhóm này"
            }
            description={
              query
                ? "Thử tìm bằng Telegram ID, @username hoặc tên khác."
                : "Khách hàng tương tác với bot sẽ tự động xuất hiện tại đây."
            }
          />
        )}
        <Pager
          offset={offset}
          pageSize={pageSize}
          changePageSize={(next) => {
            setPageSize(next);
            setOffset(0);
          }}
          total={data.total}
          more={data.has_more}
          busy={busy}
          change={setOffset}
        />
      </section>
      {selectedId !== undefined && (
        <CustomerDetailModal
          userId={selectedId}
          api={api}
          close={() => setSelectedId(undefined)}
          onAdjusted={(message) => {
            setLocalVersion((value) => value + 1);
            onBalanceAdjusted(message);
          }}
        />
      )}
    </div>
  );
}

function CustomerDetailModal({
  userId,
  api,
  close,
  onAdjusted,
}: {
  userId: number;
  api: typeof request;
  close: () => void;
  onAdjusted: (message: string) => void;
}) {
  const [detail, setDetail] = useState<CustomerDetail>();
  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState("");
  const [reloadCount, setReloadCount] = useState(0);

  const [action, setAction] = useState<"credit" | "debit">("credit");
  const [amount, setAmount] = useState("");
  const [note, setNote] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const [submitError, setSubmitError] = useState("");

  useEffect(() => {
    let disposed = false;
    setLoading(true);
    setLoadError("");
    api<CustomerDetail>(`/customers/${userId}`)
      .then((result) => {
        if (!disposed) setDetail(result);
      })
      .catch((failure: unknown) => {
        if (!disposed) setLoadError(getErrorMessage(failure));
      })
      .finally(() => {
        if (!disposed) setLoading(false);
      });
    return () => {
      disposed = true;
    };
  }, [api, userId, reloadCount]);

  async function submitAdjustment(event: React.FormEvent) {
    event.preventDefault();
    const parsed = Number(amount);
    if (!Number.isInteger(parsed) || parsed < 1 || parsed > 10_000_000) {
      setSubmitError("Số tiền phải là số nguyên từ 1 đến 10.000.000 VNĐ.");
      return;
    }
    if (note.trim().length < 2) {
      setSubmitError("Vui lòng nhập lý do điều chỉnh (tối thiểu 2 ký tự).");
      return;
    }
    setSubmitting(true);
    setSubmitError("");
    try {
      await api(`/customers/${userId}/balance`, {
        method: "POST",
        body: JSON.stringify({ action, amount: parsed, note: note.trim() }),
      });
      setAmount("");
      setNote("");
      setReloadCount((value) => value + 1);
      onAdjusted(
        action === "credit"
          ? `Đã cộng ${formatMoney(parsed)} cho khách hàng ${userId}.`
          : `Đã trừ ${formatMoney(parsed)} của khách hàng ${userId}.`,
      );
    } catch (failure: unknown) {
      setSubmitError(getErrorMessage(failure));
    } finally {
      setSubmitting(false);
    }
  }

  return (
    <Modal title="Chi tiết khách hàng" kicker={`ID ${userId}`} close={close}>
      {loading && !detail ? (
        <Skeleton lines={4} />
      ) : loadError ? (
        <div className="error-banner" role="alert">
          {loadError}
        </div>
      ) : detail ? (
        <>
          <div className="settings-list">
            <div className="settings-row">
              <span>Họ tên</span>
              <strong>{detail.full_name || "Chưa cập nhật"}</strong>
            </div>
            <div className="settings-row">
              <span>Username</span>
              <strong>{detail.username ? `@${detail.username}` : "—"}</strong>
            </div>
            <div className="settings-row">
              <span>Số dư ví</span>
              <strong>{formatMoney(detail.balance)}</strong>
            </div>
            <div className="settings-row">
              <span>Tổng nạp / Đã chi</span>
              <strong>
                {formatMoney(detail.total_topup)} /{" "}
                {formatMoney(detail.total_spent)}
              </strong>
            </div>
            <div className="settings-row">
              <span>Số đơn đã mua</span>
              <strong>{formatNumber(detail.orders_count)}</strong>
            </div>
            <div className="settings-row">
              <span>Ngày tham gia</span>
              <strong>{formatTimestamp(detail.created_at)}</strong>
            </div>
          </div>

          <form
            className="customer-balance-form mt-4"
            onSubmit={submitAdjustment}
          >
            <h3>Điều chỉnh số dư ví</h3>
            <div className="customer-balance-row">
              <div className="customer-balance-actions" role="group">
                <button
                  type="button"
                  className={`button secondary ${action === "credit" ? "active-credit" : ""}`}
                  onClick={() => setAction("credit")}
                >
                  + Cộng tiền
                </button>
                <button
                  type="button"
                  className={`button secondary ${action === "debit" ? "active-debit" : ""}`}
                  onClick={() => setAction("debit")}
                >
                  − Trừ tiền
                </button>
              </div>
              <input
                type="number"
                min={1}
                max={10000000}
                step={1}
                placeholder="Số tiền (VNĐ)"
                aria-label="Số tiền điều chỉnh"
                value={amount}
                onChange={(event) => setAmount(event.target.value)}
                required
              />
            </div>
            <input
              type="text"
              maxLength={200}
              placeholder="Ghi chú / lý do điều chỉnh…"
              aria-label="Ghi chú điều chỉnh"
              value={note}
              onChange={(event) => setNote(event.target.value)}
              required
            />
            {submitError && (
              <p className="error-text" role="alert">
                {submitError}
              </p>
            )}
            <div className="modal-footer">
              <button
                type="submit"
                className="button primary"
                disabled={submitting}
              >
                {submitting ? "Đang cập nhật…" : "Xác nhận điều chỉnh"}
              </button>
            </div>
          </form>

          {detail.adjustments.length > 0 && (
            <>
              <h4 className="customer-section-title">
                Lịch sử điều chỉnh số dư
              </h4>
              <div className="customer-activity-list">
                {detail.adjustments.map((item) => (
                  <div className="customer-activity-item" key={item.id}>
                    <div>
                      <strong>{item.note}</strong>
                      <small>
                        Admin {item.admin_id} ·{" "}
                        {formatTimestamp(item.created_at)} · Sau điều chỉnh:{" "}
                        {formatMoney(item.balance_after)}
                      </small>
                    </div>
                    <span
                      className={
                        item.delta > 0
                          ? "customer-delta-pos"
                          : "customer-delta-neg"
                      }
                    >
                      {item.delta > 0 ? "+" : ""}
                      {formatMoney(item.delta)}
                    </span>
                  </div>
                ))}
              </div>
            </>
          )}

          {detail.orders.length > 0 && (
            <>
              <h4 className="customer-section-title">Đơn hàng gần đây</h4>
              <div className="customer-activity-list">
                {detail.orders.map((order) => (
                  <div className="customer-activity-item" key={order.order_id}>
                    <div>
                      <strong>
                        {order.order_id} · {order.product_name}
                      </strong>
                      <small>
                        SL {formatNumber(order.quantity)} ·{" "}
                        {formatTimestamp(order.created_at)}
                      </small>
                    </div>
                    <strong>{formatMoney(order.amount)}</strong>
                  </div>
                ))}
              </div>
            </>
          )}

          {detail.topups.length > 0 && (
            <>
              <h4 className="customer-section-title">Yêu cầu nạp gần đây</h4>
              <div className="customer-activity-list">
                {detail.topups.map((topup) => (
                  <div className="customer-activity-item" key={topup.id}>
                    <div>
                      <strong>{topup.reference}</strong>
                      <small>
                        {topupStatusLabels[topup.status] || topup.status} ·{" "}
                        {formatTimestamp(topup.created_at)}
                      </small>
                    </div>
                    <strong>{formatMoney(topup.amount)}</strong>
                  </div>
                ))}
              </div>
            </>
          )}
        </>
      ) : null}
      <div className="modal-footer">
        <button className="button secondary" onClick={close}>
          Đóng
        </button>
      </div>
    </Modal>
  );
}
