import { useEffect, useState } from "react";
import { Building2, Check, CreditCard, Save } from "lucide-react";
import { getErrorMessage } from "./formatting";
import type { Overview } from "./types";
import "./bank-settings.css";

export interface BankSettings {
  bank_name: string;
  bank_account: string;
  bank_owner: string;
  pay2s_gateway: string;
  bank_topups_enabled: boolean;
}

function bankValues(settings: Overview["settings"]): BankSettings {
  return {
    bank_name: settings.bank_name ?? "",
    bank_account: settings.bank_account ?? "",
    bank_owner: settings.bank_owner ?? "",
    pay2s_gateway: settings.pay2s_gateway ?? "",
    bank_topups_enabled: settings.bank_topups_enabled ?? false,
  };
}

export default function BankSettingsPanel({
  settings,
  save,
}: {
  settings: Overview["settings"];
  save: (body: BankSettings) => Promise<void>;
}) {
  const [draft, setDraft] = useState(() => bankValues(settings));
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");
  useEffect(() => {
    setDraft(bankValues(settings));
  }, [
    settings.bank_name,
    settings.bank_account,
    settings.bank_owner,
    settings.pay2s_gateway,
    settings.bank_topups_enabled,
  ]);

  const fields = [
    {
      key: "bank_name",
      label: "Tên ngân hàng",
      placeholder: "VD: ACB — Ngân hàng Á Châu",
      max: 100,
    },
    {
      key: "pay2s_gateway",
      label: "Mã ngân hàng / Pay2S",
      placeholder: "VD: ACB",
      max: 30,
    },
    {
      key: "bank_account",
      label: "Số tài khoản nhận",
      placeholder: "Nhập số tài khoản",
      max: 40,
    },
    {
      key: "bank_owner",
      label: "Tên chủ tài khoản",
      placeholder: "VD: NGUYEN VAN A",
      max: 100,
    },
  ] as const;

  return (
    <section
      className="panel bank-settings"
      aria-labelledby="bank-settings-title"
    >
      <div className="panel-header">
        <div className="bank-settings-heading">
          <span className="bank-settings-icon">
            <Building2 size={21} />
          </span>
          <div>
            <h2 id="bank-settings-title">Cấu hình nạp ngân hàng</h2>
            <p>
              Quản lý tài khoản nhận và thông tin chuyển khoản hiển thị trên
              bot.
            </p>
          </div>
        </div>
        <span className={`pill ${settings.bank_topups_enabled ? "" : "muted"}`}>
          {settings.bank_topups_enabled ? "Đang nhận nạp" : "Đang tắt"}
        </span>
      </div>
      <form
        className="bank-settings-form"
        onSubmit={async (event) => {
          event.preventDefault();
          setError("");
          const body = {
            ...draft,
            bank_name: draft.bank_name.trim(),
            bank_account: draft.bank_account.trim(),
            bank_owner: draft.bank_owner.trim(),
            pay2s_gateway: draft.pay2s_gateway.trim().toUpperCase(),
          };
          if (
            body.bank_topups_enabled &&
            (!body.bank_name ||
              !body.bank_account ||
              !body.bank_owner ||
              !body.pay2s_gateway)
          ) {
            setError("Điền đầy đủ thông tin tài khoản trước khi bật nhận nạp.");
            return;
          }
          if (
            !/^[A-Za-z0-9]*$/.test(body.bank_account) ||
            !/^[A-Za-z0-9]*$/.test(body.pay2s_gateway)
          ) {
            setError(
              "Số tài khoản và mã ngân hàng chỉ gồm chữ hoặc số, không có khoảng trắng.",
            );
            return;
          }
          setSaving(true);
          try {
            await save(body);
          } catch (error) {
            setError(getErrorMessage(error));
          } finally {
            setSaving(false);
          }
        }}
      >
        <fieldset disabled={saving}>
          <div className="bank-settings-layout">
            <div>
              <div className="form-grid">
                {fields.map((field) => (
                  <div className="form-field" key={field.key}>
                    <label htmlFor={`bank-${field.key}`}>{field.label}</label>
                    <input
                      id={`bank-${field.key}`}
                      value={draft[field.key]}
                      onChange={(event) =>
                        setDraft((current) => ({
                          ...current,
                          [field.key]: event.target.value,
                        }))
                      }
                      placeholder={field.placeholder}
                      maxLength={field.max}
                      autoComplete="off"
                      required={draft.bank_topups_enabled}
                    />
                  </div>
                ))}
              </div>
              <p className="bank-settings-hint">
                Mã ngân hàng phải trùng với mã giao dịch Pay2S để tạo QR và đối
                soát đúng tài khoản.
              </p>
              <p className="bank-settings-hint">
                {settings.pay2s_enabled
                  ? "Tự động xác nhận qua Pay2S khi tài khoản nhận đã được kết nối trên Pay2S."
                  : "Giao dịch được quản trị viên đối soát và duyệt thủ công."}
              </p>
              <label className="switch-label" htmlFor="bank-topups-enabled">
                <span>
                  <strong>Cho phép nạp ngân hàng</strong>
                  <small>Tắt để ngừng tạo yêu cầu nạp mới.</small>
                </span>
                <input
                  id="bank-topups-enabled"
                  type="checkbox"
                  checked={draft.bank_topups_enabled}
                  onChange={(event) =>
                    setDraft((current) => ({
                      ...current,
                      bank_topups_enabled: event.target.checked,
                    }))
                  }
                />
              </label>
            </div>
            <aside
              className="bank-preview"
              aria-label="Xem trước thông tin ngân hàng"
            >
              <div className="bank-preview-label">
                <CreditCard size={16} /> XEM TRƯỚC
              </div>
              <h3>{draft.bank_name.trim() || "Tên ngân hàng"}</h3>
              <span className="bank-preview-caption">SỐ TÀI KHOẢN NHẬN</span>
              <strong className="bank-preview-account">
                {draft.bank_account.trim() || "•••• •••• ••••"}
              </strong>
              <span className="bank-preview-caption">CHỦ TÀI KHOẢN</span>
              <strong>{draft.bank_owner.trim() || "Tên chủ tài khoản"}</strong>
              <p>
                <Check size={14} /> QR điền sẵn số tiền và mã nạp cho từng yêu
                cầu.
              </p>
            </aside>
          </div>
          <div className="bank-settings-footer">
            <p>
              Thông tin mới áp dụng sau khi lưu. Yêu cầu đã tạo được giữ tài
              khoản nhận cũ.
            </p>
            <button className="button primary" type="submit" disabled={saving}>
              <Save size={15} />{" "}
              {saving ? "Đang lưu…" : "Lưu cấu hình ngân hàng"}
            </button>
          </div>
          {error && (
            <p role="alert" className="error-text">
              {error}
            </p>
          )}
        </fieldset>
      </form>
    </section>
  );
}
