import type { ComponentProps } from "react";
import { Boxes, Settings } from "lucide-react";
import BankSettingsPanel from "../BankSettingsPanel";
import type { Overview } from "../types";
import { formatMoney } from "../formatting";
import { Setting } from "./Setting";
import UsdtSettingsPanel from "./UsdtSettingsPanel";

export default function SettingsView({
  overview,
  saveBankSettings,
  saveUsdtSettings,
}: {
  overview: Overview;
  saveBankSettings: ComponentProps<typeof BankSettingsPanel>["save"];
  saveUsdtSettings: ComponentProps<typeof UsdtSettingsPanel>["save"];
}) {
  return (
    <>
      {" "}
      <div className="settings-grid">
        <section className="panel">
          <div className="panel-header">
            <div>
              <h2>Thông tin cửa hàng</h2>
              <p>Cấu hình hiện tại của dịch vụ.</p>
            </div>
            <Settings size={18} className="text-slate-400" />
          </div>
          <div className="settings-list">
            <Setting label="Tên cửa hàng" value={overview.shop_name} />
            <Setting label="Môi trường" value={overview.settings.environment} />
            <Setting
              label="Địa chỉ API"
              value={overview.settings.api_base_url}
            />
            <Setting
              label="Quản trị viên hiện tại"
              value={`Telegram ID ${overview.admin_id}`}
            />
          </div>
        </section>
        <section className="panel">
          <div className="panel-header">
            <div>
              <h2>Thanh toán & tài nguyên</h2>
              <p>Các giới hạn vận hành đang áp dụng.</p>
            </div>
            <Boxes size={18} className="text-slate-400" />
          </div>
          <div className="settings-list">
            <Setting
              label="Webhook Pay2S"
              value={
                <span
                  className={`pill ${overview.settings.pay2s_enabled ? "" : "muted"}`}
                >
                  {overview.settings.pay2s_enabled ? "Đang bật" : "Đang tắt"}
                </span>
              }
            />
            <Setting
              label="Nạp tiền thủ công"
              value={
                overview.settings.manual_topups_enabled
                  ? "Đang bật"
                  : "Đang tắt"
              }
            />
            <Setting
              label="Nạp USDT (BEP-20)"
              value={
                <span
                  className={`pill ${overview.settings.usdt_bep20_enabled && overview.settings.usdt_bep20_wallet ? "" : "muted"}`}
                >
                  {overview.settings.usdt_bep20_enabled &&
                  overview.settings.usdt_bep20_wallet
                    ? "Đang bật"
                    : "Đang tắt"}
                </span>
              }
            />
            <Setting
              label="Tỷ giá USDT"
              value={formatMoney(overview.settings.usdt_vnd_rate ?? 26000)}
            />
            <Setting
              label="Số đơn xử lý đồng thời"
              value={overview.settings.max_concurrent_orders}
            />
            <Setting
              label="Giới hạn file xuất"
              value={`${overview.settings.order_max_export_mb} MB`}
            />
            <Setting
              label="Giới hạn nhập TXT"
              value={`${overview.settings.inventory_import_max_mb} MB`}
            />
          </div>
        </section>
      </div>
      <BankSettingsPanel settings={overview.settings} save={saveBankSettings} />
      <UsdtSettingsPanel settings={overview.settings} save={saveUsdtSettings} />
      <p className="settings-note">
        Thông tin nhận nạp được lưu và áp dụng ngay trên bot. Token bot và khóa
        webhook vẫn được quản lý qua cấu hình dịch vụ, không hiển thị trên trang
        này.
      </p>
    </>
  );
}
