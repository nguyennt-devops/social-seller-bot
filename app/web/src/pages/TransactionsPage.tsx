import {
  ArrowDownLeft,
  CheckCheck,
  Clock3,
  Search,
  ShieldAlert,
  X,
} from "lucide-react";
import { Empty, Pager } from "../components/Common";
import { Modal } from "../components/Modal";
import IssueForm from "../features/transactions/ReconciliationForm";
import { formatMoney, formatNumber, formatTimestamp } from "../lib/formatters";
import type {
  PaymentTarget,
  Transaction,
  TransactionsData,
  TransactionStatus,
} from "../lib/types";
import "../styles/transactions.css";

const transactionLabels = {
  all: "Tất cả",
  success: "Thành công",
  review: "Cần đối soát",
  expired: "Hết hạn",
  pending: "Chờ thanh toán",
  closed: "Đã đóng",
};
const sourceLabels = {
  manual: "Ghi nhận thủ công",
  request: "Yêu cầu nạp",
  reconciliation: "Đối soát thủ công",
  pay2s: "Pay2S",
  usdt_bep20: "USDT BEP-20",
};
const reasons: Record<string, string> = {
  missing_reference: "Thiếu mã nạp",
  ambiguous_reference: "Nhiều mã nạp trong nội dung",
  topup_not_found: "Không tìm thấy yêu cầu nạp",
  amount_mismatch: "Số tiền không khớp",
  topup_rejected: "Yêu cầu đã bị từ chối",
  topup_expired: "Tiền đến sau thời hạn",
  already_approved: "Yêu cầu đã được cộng tiền",
  wrong_destination: "Sai tài khoản nhận",
  admin_dismissed: "Đã kết thúc đối soát",
  expired: "Quá thời hạn thanh toán",
  rejected: "Yêu cầu đã bị từ chối",
  pending: "Đang chờ khách thanh toán",
};

function TransactionBadge({ status }: { status: Transaction["status"] }) {
  return (
    <span className={`transaction-badge ${status}`}>
      <i />
      {transactionLabels[status]}
    </span>
  );
}

export default function Transactions({
  data,
  ready,
  busy,
  status,
  query,
  offset,
  pageSize,
  changeStatus,
  changeQuery,
  changeOffset,
  changePageSize,
  open,
}: {
  data: TransactionsData;
  ready: boolean;
  busy: boolean;
  status: TransactionStatus;
  query: string;
  offset: number;
  pageSize: number;
  changeStatus: (status: TransactionStatus) => void;
  changeQuery: (query: string) => void;
  changeOffset: (offset: number) => void;
  changePageSize: (pageSize: number) => void;
  open: (transaction: Transaction) => void;
}) {
  const metrics = [
    {
      label: "Tổng tiền đã nạp",
      value: formatMoney(data.summary.credited_amount),
      note: "Đã cộng vào ví khách hàng",
      icon: ArrowDownLeft,
      tone: "success",
    },
    {
      label: "Thành công",
      value: formatNumber(data.summary.success),
      note: "Giao dịch đã hoàn tất",
      icon: CheckCheck,
      tone: "success",
    },
    {
      label: "Cần đối soát",
      value: formatNumber(data.summary.review),
      note: "Giao dịch cần kiểm tra",
      icon: ShieldAlert,
      tone: "review",
    },
    {
      label: "Hết hạn",
      value: formatNumber(data.summary.expired),
      note: "Yêu cầu chưa nhận thanh toán",
      icon: Clock3,
      tone: "expired",
    },
  ];
  return (
    <div className="transactions-page">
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
      <section className="panel transaction-panel">
        <div className="panel-header">
          <div>
            <h2>Lịch sử nạp tiền</h2>
            <p>Theo dõi thanh toán và kết quả ghi nhận vào ví khách hàng.</p>
          </div>
          <span className="small-chip">
            {formatNumber(data.summary.total)} giao dịch
          </span>
        </div>
        <div className="transaction-filters">
          <div
            className="transaction-tabs"
            role="group"
            aria-label="Trạng thái giao dịch"
          >
            {(Object.keys(transactionLabels) as TransactionStatus[]).map(
              (key) => (
                <button
                  key={key}
                  aria-pressed={status === key}
                  className={status === key ? "selected" : ""}
                  onClick={() => changeStatus(key)}
                >
                  {transactionLabels[key]}
                  <span>
                    {formatNumber(
                      key === "all" ? data.summary.total : data.summary[key],
                    )}
                  </span>
                </button>
              ),
            )}
          </div>
          <div className="transaction-search-row">
            <div className="search-field">
              <Search size={17} />
              <input
                aria-label="Tìm giao dịch"
                placeholder="Tìm mã nạp, khách hàng, mã giao dịch…"
                value={query}
                maxLength={100}
                onChange={(event) => changeQuery(event.target.value)}
              />
              {query && (
                <button
                  className="transaction-clear"
                  aria-label="Xóa tìm kiếm giao dịch"
                  onClick={() => changeQuery("")}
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
                  <th>Giao dịch</th>
                  <th>Khách hàng</th>
                  <th>Số tiền</th>
                  <th>Trạng thái</th>
                  <th>Thời gian</th>
                  <th>Thao tác</th>
                </tr>
              </thead>
              <tbody>
                {data.items.map((item) => (
                  <tr key={item.id}>
                    <td data-label="Giao dịch">
                      <strong className="transaction-reference">
                        {item.reference || "Chưa xác định mã nạp"}
                      </strong>
                      <small className="transaction-secondary">
                        {item.payment?.external_id ||
                          `Yêu cầu #${item.id.split(":")[1]}`}
                      </small>
                    </td>
                    <td data-label="Khách hàng">
                      <strong className="transaction-customer">
                        {item.full_name ||
                          (item.user_id
                            ? `Khách hàng ${item.user_id}`
                            : "Chưa xác định")}
                      </strong>
                      <small className="transaction-secondary">
                        {item.user_id
                          ? `ID ${item.user_id}`
                          : "Cần xác minh người nhận"}
                      </small>
                    </td>
                    <td data-label="Số tiền">
                      <strong
                        className={`transaction-amount ${item.status === "success" ? "success" : ""}`}
                      >
                        {formatMoney(item.amount)}
                      </strong>
                      <small className="transaction-secondary">
                        {sourceLabels[item.source]}
                      </small>
                    </td>
                    <td data-label="Trạng thái">
                      <TransactionBadge status={item.status} />
                      {item.status === "review" && (
                        <small className="transaction-secondary">
                          {reasons[item.reason] || "Cần kiểm tra giao dịch"}
                        </small>
                      )}
                    </td>
                    <td data-label="Thời gian">
                      <span>
                        {new Date(item.created_at * 1000).toLocaleDateString(
                          "vi-VN",
                          {
                            timeZone: "Asia/Bangkok",
                            day: "2-digit",
                            month: "2-digit",
                            year: "numeric",
                          },
                        )}
                      </span>
                      <small className="transaction-secondary">
                        {new Date(item.created_at * 1000).toLocaleTimeString(
                          "vi-VN",
                          {
                            timeZone: "Asia/Bangkok",
                            hour: "2-digit",
                            minute: "2-digit",
                          },
                        )}
                      </small>
                    </td>
                    <td data-label="Thao tác">
                      <button
                        className={`button ${item.status === "review" ? "secondary transaction-review-button" : "secondary"}`}
                        aria-label={`${item.status === "review" ? "Đối soát" : "Chi tiết"} ${item.payment?.external_id || item.reference || item.id}`}
                        onClick={() => open(item)}
                      >
                        {item.status === "review" ? "Đối soát" : "Chi tiết"}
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
                ? "Không tìm thấy giao dịch"
                : "Chưa có giao dịch trong nhóm này"
            }
            description={
              query
                ? "Thử mã giao dịch, mã nạp hoặc tên khách hàng khác."
                : "Giao dịch phù hợp sẽ tự động xuất hiện tại đây."
            }
          />
        )}
        <Pager
          offset={offset}
          pageSize={pageSize}
          changePageSize={changePageSize}
          total={data.total}
          more={data.has_more}
          busy={busy || !ready}
          change={changeOffset}
        />
      </section>
      <p className="transaction-caption">
        Giao dịch hợp lệ được ghi nhận tự động. Khoản tiền nhận sau thời hạn
        được chuyển sang đối soát.
      </p>
    </div>
  );
}

export function TransactionDetails({
  transaction: item,
  close,
}: {
  transaction: Transaction;
  close: () => void;
}) {
  const details = [
    ["Mã nạp", item.reference || "Chưa xác định"],
    ["Khách hàng", item.full_name || "Chưa xác định"],
    ["Telegram ID", item.user_id ?? "—"],
    ["Kênh ghi nhận", sourceLabels[item.source]],
    ["Thời gian tạo", formatTimestamp(item.created_at)],
    ...(item.completed_at
      ? [["Thời gian hoàn tất", formatTimestamp(item.completed_at)]]
      : []),
    ...(item.expires_at
      ? [["Thời hạn thanh toán", formatTimestamp(item.expires_at)]]
      : []),
    ...(item.payment
      ? [
          ["Mã giao dịch", item.payment.external_id],
          ["Mã giao dịch ngân hàng", item.payment.transaction_number],
          [
            "Tài khoản nhận",
            `${item.payment.gateway} · ${item.payment.account_number}`,
          ],
        ]
      : []),
  ];
  return (
    <Modal title="Chi tiết giao dịch" kicker="Giao dịch" close={close}>
      <div className="transaction-detail-heading">
        <TransactionBadge status={item.status} />
        <strong>{formatMoney(item.amount)}</strong>
      </div>
      <div className="settings-list">
        {details.map(([label, value]) => (
          <div className="settings-row" key={label}>
            <span>{label}</span>
            <strong>{value}</strong>
          </div>
        ))}
      </div>
      {reasons[item.reason] && item.status !== "success" && (
        <div className="format-box">
          <span>Thông tin trạng thái</span>
          <p>{reasons[item.reason]}</p>
        </div>
      )}
      {item.payment?.content && (
        <div className="format-box">
          <span>Nội dung chuyển khoản</span>
          <code>{item.payment.content}</code>
        </div>
      )}
      <div className="modal-footer">
        <button className="button secondary" onClick={close}>
          Đóng
        </button>
      </div>
    </Modal>
  );
}

export function TransactionDialog({
  transaction,
  api,
  close,
  complete,
}: {
  transaction: Transaction;
  api: <ResponseBody>(
    path: string,
    options?: RequestInit,
  ) => Promise<ResponseBody>;
  close: () => void;
  complete: (text: string) => void;
}) {
  const payment = transaction.payment;
  if (!payment || (transaction.status !== "review" && !payment.resolution))
    return <TransactionDetails transaction={transaction} close={close} />;
  return (
    <IssueForm
      issue={payment}
      close={close}
      preview={(reference) =>
        api<PaymentTarget>(
          `/payment-issues/${payment.id}/target?reference=${encodeURIComponent(reference)}`,
        )
      }
      save={async (body) => {
        await api(`/payment-issues/${payment.id}/resolve`, {
          method: "POST",
          body: JSON.stringify(body),
        });
        complete(
          body.action === "credit"
            ? "Đã đối soát và ghi nhận vào ví khách hàng."
            : "Đã đóng giao dịch và lưu kết quả đối soát.",
        );
      }}
    />
  );
}
