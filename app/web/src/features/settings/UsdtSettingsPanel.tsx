import { useEffect, useState } from "react";
import { CreditCard } from "lucide-react";
import { getErrorMessage } from "../../lib/formatters";
import type { Overview } from "../../lib/types";
export default function UsdtSettingsPanel({
  settings,
  save,
}: {
  settings: Overview["settings"];
  save: (body: {
    usdt_vnd_rate: number;
    usdt_bep20_wallet: string;
    usdt_bep20_enabled: boolean;
  }) => Promise<void>;
}) {
  const [enabled, setEnabled] = useState(!!settings.usdt_bep20_enabled);
  const [wallet, setWallet] = useState(settings.usdt_bep20_wallet ?? "");
  const [rate, setRate] = useState(String(settings.usdt_vnd_rate ?? 26000));
  const [saving, setSaving] = useState(false);
  const [formError, setFormError] = useState("");

  useEffect(() => {
    setEnabled(!!settings.usdt_bep20_enabled);
    setWallet(settings.usdt_bep20_wallet ?? "");
    setRate(String(settings.usdt_vnd_rate ?? 26000));
  }, [
    settings.usdt_bep20_enabled,
    settings.usdt_bep20_wallet,
    settings.usdt_vnd_rate,
  ]);

  return (
    <section className="panel" style={{ marginTop: 20 }}>
      <div className="panel-header">
        <div>
          <h2>Cấu hình nạp USDT (BEP-20)</h2>
          <p>
            Cập nhật ví nhận và tỷ giá. Bot tự động kiểm tra giao dịch khi có
            yêu cầu nạp đang chờ.
          </p>
        </div>
        <CreditCard size={18} className="text-slate-400" />
      </div>
      <form
        style={{ padding: "0 24px 24px" }}
        onSubmit={async (event) => {
          event.preventDefault();
          setFormError("");
          const parsedRate = Number(rate.trim());
          if (
            !Number.isInteger(parsedRate) ||
            parsedRate < 1000 ||
            parsedRate > 1_000_000
          ) {
            setFormError(
              "Tỷ giá USDT/VND phải là số nguyên từ 1.000 đến 1.000.000.",
            );
            return;
          }
          setSaving(true);
          try {
            await save({
              usdt_vnd_rate: parsedRate,
              usdt_bep20_wallet: wallet.trim(),
              usdt_bep20_enabled: enabled,
            });
          } catch (error) {
            setFormError(getErrorMessage(error));
          } finally {
            setSaving(false);
          }
        }}
      >
        <fieldset
          disabled={saving}
          style={{ border: 0, padding: 0, margin: 0 }}
        >
          <div className="form-grid" style={{ marginTop: 16 }}>
            <div className="form-field">
              <label htmlFor="usdt-wallet">Địa chỉ ví nhận BEP-20 (BSC)</label>
              <input
                id="usdt-wallet"
                placeholder="0x..."
                value={wallet}
                onChange={(event) => setWallet(event.target.value)}
              />
            </div>
            <div className="form-field">
              <label htmlFor="usdt-rate">Tỷ giá USDT / VND</label>
              <input
                id="usdt-rate"
                type="number"
                min={1000}
                max={1000000}
                value={rate}
                onChange={(event) => setRate(event.target.value)}
              />
            </div>
          </div>
          <label className="switch-label" htmlFor="usdt-enabled">
            <span>Cho phép khách hàng nạp tiền qua USDT (BEP-20)</span>
            <input
              id="usdt-enabled"
              type="checkbox"
              checked={enabled}
              onChange={(event) => setEnabled(event.target.checked)}
            />
          </label>
          {formError && (
            <p role="alert" className="error-text">
              {formError}
            </p>
          )}
          <div
            style={{
              marginTop: 16,
              display: "flex",
              justifyContent: "flex-end",
            }}
          >
            <button type="submit" className="button primary" disabled={saving}>
              {saving ? "Đang lưu…" : "Lưu cấu hình USDT"}
            </button>
          </div>
        </fieldset>
      </form>
    </section>
  );
}
