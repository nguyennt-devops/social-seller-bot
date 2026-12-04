import { useState } from "react";
import type { FormEvent } from "react";
import { Check, LoaderCircle, Search } from "lucide-react";
import { Modal } from "../../components/Modal";
import { getErrorMessage, formatMoney, formatTimestamp } from "../../lib/formatters";
import type { PaymentIssue, PaymentTarget } from "../../lib/types";

export type IssueResolution = {
  action: "credit" | "dismiss";
  reference: string;
  note: string;
};

export default function IssueForm({
  issue,
  preview,
  save,
  close,
}: {
  issue: PaymentIssue;
  preview: (reference: string) => Promise<PaymentTarget>;
  save: (body: IssueResolution) => Promise<void>;
  close: () => void;
}) {
  const [action, setAction] = useState<"credit" | "dismiss">("credit");
  const [reference, setReference] = useState(issue.reference ?? "");
  const [target, setTarget] = useState<PaymentTarget>();
  const [note, setNote] = useState("");
  const [confirmed, setConfirmed] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  async function lookup() {
    setBusy(true);
    setError("");
    setTarget(undefined);
    setConfirmed(false);
    try {
      setTarget(await preview(reference.trim()));
    } catch (error) {
      setError(getErrorMessage(error));
    } finally {
      setBusy(false);
    }
  }
  async function submit(event: FormEvent) {
    event.preventDefault();
    if (busy || !confirmed || (action === "credit" && !target)) return;
    setBusy(true);
    setError("");
    try {
      await save({
        action,
        reference: target?.reference ?? "",
        note: note.trim(),
      });
    } catch (error) {
      setError(getErrorMessage(error));
      setBusy(false);
    }
  }
  return (
    <Modal
      title={issue.resolution ? "Chi tiết đối soát" : "Đối soát giao dịch"}
      kicker="Đối soát"
      close={close}
      busy={busy}
    >
      <div className="settings-list">
        <div className="settings-row">
          <span>Giao dịch Pay2S</span>
          <strong>{issue.external_id}</strong>
        </div>
        <div className="settings-row">
          <span>Mã giao dịch ngân hàng</span>
          <strong>{issue.transaction_number || "—"}</strong>
        </div>
        <div className="settings-row">
          <span>Tài khoản nhận</span>
          <strong>
            {issue.gateway} · {issue.account_number || "—"}
          </strong>
        </div>
        <div className="settings-row">
          <span>Thời gian ghi nhận</span>
          <strong>{formatTimestamp(issue.received_at)}</strong>
        </div>
      </div>
      <div className="confirm-amount">
        <span>Số tiền thực nhận</span>
        <strong>{formatMoney(issue.amount)}</strong>
      </div>
      <div className="format-box">
        <span>Nội dung chuyển khoản</span>
        <code>{issue.content || "Không có nội dung"}</code>
      </div>
      {issue.resolution ? (
        <>
          <div className="settings-list">
            <div className="settings-row">
              <span>Kết quả</span>
              <strong>
                {issue.resolution === "credit"
                  ? "Đã cộng ví"
                  : "Đã đóng, không cộng ví"}
              </strong>
            </div>
            {issue.resolved_reference && (
              <div className="settings-row">
                <span>Mã nạp đã đối soát</span>
                <strong>
                  {issue.resolved_reference} · User {issue.resolved_user_id}
                </strong>
              </div>
            )}
            <div className="settings-row">
              <span>Người xử lý</span>
              <strong>ID {issue.admin_id}</strong>
            </div>
            <div className="settings-row">
              <span>Xử lý lúc</span>
              <strong>
                {issue.resolved_at ? formatTimestamp(issue.resolved_at) : "—"}
              </strong>
            </div>
          </div>
          <div className="format-box">
            <span>Ghi chú xử lý</span>
            <code>{issue.note}</code>
          </div>
          <div className="modal-footer">
            <button className="button secondary" onClick={close}>
              Đóng
            </button>
          </div>
        </>
      ) : (
        <form onSubmit={submit}>
          <fieldset disabled={busy} className="border-0 p-0 m-0">
            <div className="form-field">
              <label htmlFor="issue-action">Hướng xử lý</label>
              <select
                id="issue-action"
                value={action}
                onChange={(event) => {
                  setAction(event.target.value as "credit" | "dismiss");
                  setConfirmed(false);
                  setError("");
                }}
              >
                <option value="credit">Đối soát và cộng ví</option>
                <option value="dismiss">Đóng giao dịch, không cộng ví</option>
              </select>
            </div>
            {action === "credit" && (
              <>
                <div className="form-field">
                  <label htmlFor="issue-reference">Mã nạp của khách hàng</label>
                  <input
                    id="issue-reference"
                    value={reference}
                    maxLength={64}
                    required
                    onChange={(event) => {
                      setReference(event.target.value);
                      setTarget(undefined);
                      setConfirmed(false);
                      setError("");
                    }}
                  />
                  <p className="field-help">
                    Chọn mã nạp của đúng khách có số tiền khớp giao dịch thực
                    nhận. Yêu cầu đã cộng ví không thể dùng lại.
                  </p>
                  <button
                    type="button"
                    className="button secondary mt-3"
                    disabled={!reference.trim()}
                    onClick={lookup}
                  >
                    <Search size={16} />
                    Kiểm tra mã nạp
                  </button>
                </div>
                {target && (
                  <div className="format-box">
                    <span>Khách hàng nhận tiền</span>
                    <strong>
                      {target.full_name} · User {target.user_id}
                    </strong>
                    <p>
                      {target.reference} · {formatMoney(target.amount)}
                    </p>
                  </div>
                )}
              </>
            )}
            <div className="form-field">
              <label htmlFor="issue-note">Ghi chú xử lý</label>
              <textarea
                id="issue-note"
                value={note}
                onChange={(event) => setNote(event.target.value)}
                minLength={3}
                maxLength={500}
                required
                placeholder="Kết quả kiểm tra ngân hàng và lý do xử lý…"
              />
            </div>
            <label className="switch-label" htmlFor="issue-confirmed">
              {action === "credit"
                ? "Tôi đã xác nhận tiền vào ngân hàng và đúng khách hàng nhận tiền."
                : "Tôi xác nhận đóng giao dịch này, không cộng tiền vào ví."}
              <input
                id="issue-confirmed"
                type="checkbox"
                checked={confirmed}
                required
                onChange={(event) => setConfirmed(event.target.checked)}
              />
            </label>
            {error && (
              <p className="error-text" role="alert">
                {error}
              </p>
            )}
            <div className="modal-footer">
              <button
                type="button"
                className="button secondary"
                onClick={close}
              >
                Hủy
              </button>
              <button
                className="button primary"
                disabled={
                  !confirmed ||
                  note.trim().length < 3 ||
                  (action === "credit" && !target)
                }
              >
                {busy ? (
                  <LoaderCircle size={16} className="animate-spin" />
                ) : (
                  <Check size={16} />
                )}
                {action === "credit"
                  ? "Xác nhận cộng ví"
                  : "Xác nhận đóng giao dịch"}
              </button>
            </div>
          </fieldset>
        </form>
      )}
    </Modal>
  );
}
