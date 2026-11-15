import { useCallback, useEffect, useRef, useState } from "react";
import type { ReactNode } from "react";
import {
  ArrowDownToLine,
  ArrowRight,
  Boxes,
  ChevronRight,
  CircleHelp,
  CreditCard,
  LayoutDashboard,
  LogOut,
  Package,
  Plus,
  RefreshCw,
  Search,
  Settings,
  ShieldAlert,
  Sparkles,
  Users,
} from "lucide-react";
import type { LucideIcon } from "lucide-react";
import ServerStatus from "./ServerStatus";
import BankSettingsPanel from "./BankSettingsPanel";
import RevenueChart from "./RevenueChart";
import Transactions, { TransactionDialog } from "./Transactions";
import {
  ApiError,
  message,
  money,
  number,
  request,
  verifyAdmin,
  restoreAdminSession,
  titleCase,
} from "./api";
import {
  CreateButton,
  Empty,
  ImportForm,
  Login,
  ProductForm,
  ProductTable,
  DeleteProductForm,
  Skeleton,
} from "./components";
import type {
  Overview,
  RevenuePeriod,
  Product,
  Transaction,
  TransactionsData,
  TransactionStatus,
  View,
} from "./types";

const navigation: {
  id: View;
  label: string;
  description: string;
  icon: LucideIcon;
}[] = [
  {
    id: "overview",
    label: "Tổng quan",
    description: "Một góc nhìn rõ ràng về hoạt động cửa hàng.",
    icon: LayoutDashboard,
  },
  {
    id: "products",
    label: "Sản phẩm",
    description: "Sắp xếp danh mục, cập nhật giá và trạng thái hiển thị.",
    icon: Package,
  },
  {
    id: "inventory",
    label: "Kho tài nguyên",
    description: "Theo dõi tồn kho và bổ sung tài khoản cho cửa hàng.",
    icon: Boxes,
  },
  {
    id: "transactions",
    label: "Giao dịch",
    description: "Theo dõi toàn bộ giao dịch nạp tiền và đối soát thanh toán.",
    icon: CreditCard,
  },
  {
    id: "settings",
    label: "Cấu hình",
    description: "Thông tin vận hành và cấu hình đang được áp dụng.",
    icon: Settings,
  },
];
type ModalState =
  | { type: "product"; product?: Product }
  | { type: "delete-product"; product: Product }
  | { type: "import"; product?: Product; products: Product[] }
  | { type: "transaction"; transaction: Transaction };
type Data = {
  overview: Overview;
  products: Product[];
  transactions: TransactionsData;
  transactionKey: string;
  transactionOffset: number;
};
const currentView = (): View => {
  const pathname = location.pathname.replace(/\/+$/, "");
  const route =
    pathname === "/admin"
      ? location.hash.slice(1)
      : pathname.slice("/admin/".length);
  return route === "topups" || route === "issues"
    ? "transactions"
    : (navigation.find((item) => item.id === route)?.id ?? "overview");
};
const viewPath = (view: View) => `/admin/${view}`;

export default function App() {
  const [authenticated, setAuthenticated] = useState(false),
    [view, setView] = useState<View>(currentView);
  const [restoring, setRestoring] = useState(true),
    [restoreError, setRestoreError] = useState(""),
    [restoreVersion, setRestoreVersion] = useState(0);
  const [data, setData] = useState<Data>(),
    [error, setError] = useState(""),
    [busy, setBusy] = useState(false);
  const [version, setVersion] = useState(0),
    [updated, setUpdated] = useState<Date>();
  const [transactionOffset, setTransactionOffset] = useState(0);
  const [revenuePeriod, setRevenuePeriod] = useState<RevenuePeriod>("7days");
  const [transactionStatus, setTransactionStatus] =
    useState<TransactionStatus>("all");
  const [transactionQuery, setTransactionQuery] = useState("");
  const [appliedQuery, setAppliedQuery] = useState("");
  const transactionKey = JSON.stringify([
    transactionStatus,
    appliedQuery,
    transactionOffset,
  ]);
  const foregroundVersion = useRef<number>(-1);
  const [modal, setModal] = useState<ModalState>(),
    [toast, setToast] = useState("");
  const [search, setSearch] = useState(""),
    [filter, setFilter] = useState("all");

  useEffect(() => {
    const changed = () => {
      const next = currentView();
      if (location.pathname !== viewPath(next)) {
        history.replaceState(null, "", `${viewPath(next)}${location.search}`);
      }
      setView(next);
      setModal(undefined);
    };
    changed();
    window.addEventListener("popstate", changed);
    return () => window.removeEventListener("popstate", changed);
  }, []);
  useEffect(() => {
    setSearch("");
    setFilter("all");
    window.scrollTo({ top: 0, behavior: "auto" });
  }, [view]);
  useEffect(() => {
    document.title = authenticated
      ? `Seller · ${titleCase(navigation.find((item) => item.id === view)!.label)}`
      : "Bot Manager · Xác Minh Admin";
  }, [authenticated, view]);
  useEffect(() => {
    if (!toast) return;
    const timeout = setTimeout(() => setToast(""), 6000);
    return () => clearTimeout(timeout);
  }, [toast]);
  useEffect(() => {
    if (transactionQuery.trim() === appliedQuery) return;
    const timer = window.setTimeout(() => {
      setAppliedQuery(transactionQuery.trim());
      setTransactionOffset(0);
    }, 300);
    return () => window.clearTimeout(timer);
  }, [transactionQuery, appliedQuery]);

  const clearSession = useCallback(() => {
    foregroundVersion.current = -1;
    setAuthenticated(false);
    setData(undefined);
    setBusy(false);
    setUpdated(undefined);
    setModal(undefined);
    setError("");
    setTransactionOffset(0);
    setRevenuePeriod("7days");
    setTransactionStatus("all");
    setTransactionQuery("");
    setAppliedQuery("");
  }, []);
  const logout = useCallback(async () => {
    try {
      await request("/auth/logout", { method: "POST" });
      clearSession();
    } catch (error) {
      setToast(message(error));
    }
  }, [clearSession]);

  useEffect(() => {
    const controller = new AbortController();
    setRestoring(true);
    setRestoreError("");
    restoreAdminSession(controller.signal)
      .then(() => {
        if (!controller.signal.aborted) setAuthenticated(true);
      })
      .catch((error) => {
        if (controller.signal.aborted) return;
        if (error instanceof ApiError && [401, 403].includes(error.status))
          clearSession();
        else setRestoreError(message(error));
      })
      .finally(() => {
        if (!controller.signal.aborted) setRestoring(false);
      });
    return () => controller.abort();
  }, [clearSession, restoreVersion]);
  const api = useCallback(
    async <T,>(path: string, options?: RequestInit): Promise<T> => {
      try {
        return await request<T>(path, options);
      } catch (error) {
        if (
          !options?.signal?.aborted &&
          error instanceof ApiError &&
          [401, 403].includes(error.status)
        ) {
          clearSession();
          setToast("Phiên quản trị đã kết thúc. Vui lòng đăng nhập lại.");
        }
        throw error;
      }
    },
    [clearSession],
  );

  useEffect(() => {
    if (!authenticated) return;
    let disposed = false;
    let pending: AbortController | undefined;
    let timer: number | undefined;
    let failures = 0;
    const available = () => !document.hidden && navigator.onLine;
    setError(
      navigator.onLine
        ? ""
        : "Mất kết nối mạng. Dữ liệu sẽ tự cập nhật khi kết nối trở lại.",
    );

    async function load(foreground = false) {
      if (disposed || pending || !available()) return;
      window.clearTimeout(timer);
      const controller = new AbortController();
      pending = controller;
      const current = () => !disposed && pending === controller;
      if (foreground) setBusy(true);
      const options = { signal: controller.signal };
      try {
        const [overview, products, transactions] = await Promise.all([
          api<Overview>(`/overview?period=${revenuePeriod}`, options),
          api<{ items: Product[] }>("/products", options),
          api<TransactionsData>(
            `/transactions?offset=${transactionOffset}&status=${transactionStatus}&q=${encodeURIComponent(appliedQuery)}`,
            options,
          ),
        ]);
        if (!current()) return;
        // Another admin can resolve the last exceptions on this page.
        if (transactionOffset > 0 && !transactions.items.length) {
          setTransactionOffset(
            Math.max(0, Math.floor((transactions.total - 1) / 20) * 20),
          );
          return;
        }
        setData({
          overview,
          products: products.items,
          transactions,
          transactionKey,
          transactionOffset,
        });
        setUpdated(new Date());
        setError("");
        failures = 0;
      } catch (error) {
        if (!current()) return;
        failures += 1;
        setError(message(error));
        // Cancel the remaining requests if one part of the snapshot failed.
        controller.abort();
      } finally {
        if (current()) {
          pending = undefined;
          setBusy(false);
          if (available()) {
            const delay = Math.min(
              30000,
              5000 * 2 ** Math.min(3, Math.max(0, failures - 1)),
            );
            timer = window.setTimeout(() => void load(), delay);
          }
        }
      }
    }

    function pause() {
      window.clearTimeout(timer);
      pending?.abort();
      pending = undefined;
      setBusy(false);
    }
    function resume() {
      if (available()) void load();
    }
    function visibilityChanged() {
      if (document.hidden) pause();
      else resume();
    }
    function offline() {
      pause();
      setError("Mất kết nối mạng. Dữ liệu sẽ tự cập nhật khi kết nối trở lại.");
    }

    const foreground = foregroundVersion.current !== version;
    foregroundVersion.current = version;
    void load(foreground);
    window.addEventListener("focus", resume);
    window.addEventListener("online", resume);
    window.addEventListener("offline", offline);
    document.addEventListener("visibilitychange", visibilityChanged);
    return () => {
      disposed = true;
      window.clearTimeout(timer);
      pending?.abort();
      window.removeEventListener("focus", resume);
      window.removeEventListener("online", resume);
      window.removeEventListener("offline", offline);
      document.removeEventListener("visibilitychange", visibilityChanged);
    };
  }, [
    authenticated,
    version,
    revenuePeriod,
    transactionOffset,
    transactionStatus,
    appliedQuery,
    transactionKey,
    api,
  ]);

  async function login(candidate: string) {
    await verifyAdmin(candidate);
    setAuthenticated(true);
  }
  function refresh() {
    setVersion((value) => value + 1);
  }
  function success(text: string) {
    setModal(undefined);
    setToast(text);
    refresh();
  }
  function go(next: View) {
    if (location.pathname !== viewPath(next) || location.hash) {
      history.pushState(null, "", `${viewPath(next)}${location.search}`);
    }
    setView(next);
    setModal(undefined);
  }
  const edit = (product: Product) => setModal({ type: "product", product });
  const remove = (product: Product) =>
    setModal({ type: "delete-product", product });
  const upload = (product?: Product) =>
    setModal({ type: "import", product, products: data?.products ?? [] });
  async function saveProduct(body: object, id?: number) {
    await api(id ? `/products/${id}` : "/products", {
      method: id ? "PATCH" : "POST",
      body: JSON.stringify(body),
    });
    success(
      id
        ? "Đã lưu thay đổi sản phẩm."
        : "Đã tạo sản phẩm. Bạn có thể nhập kho ngay.",
    );
  }
  async function importStock(file: File, product: Product) {
    const result = await api<{ added: number; skipped: number }>(
      `/products/${product.id}/inventory`,
      {
        method: "POST",
        body: file,
        headers: {
          "Content-Type": "text/plain; charset=utf-8",
          "X-Product-Format": product.format,
        },
      },
    );
    success(
      `Đã nhập ${number(result.added)} tài khoản · Bỏ qua ${number(result.skipped)} tài khoản trùng.`,
    );
  }

  if (restoring || restoreError)
    return (
      <main className="auth-screen">
        <section className="auth-card">
          <h1>Bot Manager</h1>
          {restoreError ? (
            <>
              <p role="alert" className="error-text">
                {restoreError}
              </p>
              <button
                className="button primary wide"
                onClick={() => setRestoreVersion((v) => v + 1)}
              >
                Thử lại kết nối
              </button>
            </>
          ) : (
            <p role="status" className="mt-4">
              <span className="spinner" />
              Đang kiểm tra phiên đăng nhập…
            </p>
          )}
        </section>
      </main>
    );
  if (!authenticated)
    return (
      <>
        <Login onLogin={login} />
        {toast && (
          <div className="toast" role="status">
            {toast}
          </div>
        )}
      </>
    );
  const page = navigation.find((item) => item.id === view)!;
  const stats = data?.overview.stats;
  const products = data?.products ?? [];
  const filtered = products.filter(
    (p) =>
      `${p.name} ${p.id} ${p.product_type}`
        .toLocaleLowerCase("vi")
        .includes(search.toLocaleLowerCase("vi")) &&
      (filter === "all" ||
        (filter === "active" && !!p.active) ||
        (filter === "hidden" && !p.active) ||
        (filter === "empty" && p.stock === 0)),
  );
  const stock = products.reduce((sum, p) => sum + p.stock, 0);
  const primaryAction =
    view === "products" || view === "overview" ? (
      <CreateButton click={() => setModal({ type: "product" })} />
    ) : view === "inventory" ? (
      <button
        className="button primary"
        onClick={() => upload()}
        disabled={!products.length}
      >
        <Plus size={16} />
        Nhập kho TXT
      </button>
    ) : null;

  return (
    <>
      <a
        href="#main"
        className="skip-link"
        onClick={(e) => {
          e.preventDefault();
          document.getElementById("main")?.focus();
        }}
      >
        Đến nội dung chính
      </a>
      <div className="workspace">
        <aside className="sidebar">
          <div className="shop-switch">
            <span className="shop-avatar">B</span>
            <div>
              <strong title="Bot Manager">Bot Manager</strong>
            </div>
          </div>
          <span className="nav-label">Quản lí</span>
          <nav aria-label="Điều hướng chính">
            {navigation.map(({ id, label, icon: Icon }) => (
              <a
                key={id}
                href={viewPath(id)}
                onClick={(event) => {
                  if (
                    event.button !== 0 ||
                    event.metaKey ||
                    event.ctrlKey ||
                    event.shiftKey ||
                    event.altKey
                  )
                    return;
                  event.preventDefault();
                  go(id);
                }}
                className={view === id ? "active" : ""}
                aria-current={view === id ? "page" : undefined}
                aria-label={label}
                title={titleCase(label)}
              >
                <Icon size={19} />
                <span className="nav-text">{label}</span>
                {id === "transactions" && !!stats?.payment_issues && (
                  <span className="nav-badge">
                    {number(stats.payment_issues)}
                  </span>
                )}
              </a>
            ))}
          </nav>
          <div className="sidebar-note">
            <Sparkles className="note-icon" size={20} />
            <strong>
              {data?.overview.demo_mode
                ? "Dữ liệu mô phỏng"
                : "Đồng bộ cùng bot"}
            </strong>
            <p>
              {data?.overview.demo_mode
                ? "Thao tác chỉ ảnh hưởng dữ liệu demo."
                : "Thay đổi trên web được lưu trực tiếp vào cửa hàng Telegram."}
            </p>
          </div>
          <div className="admin-profile">
            <div className="avatar">AD</div>
            <div>
              <strong>Quản trị viên</strong>
              <small>ID {data?.overview.admin_id ?? "…"}</small>
            </div>
            <button
              onClick={logout}
              className="icon-button"
              title="Đăng Xuất"
              aria-label="Đăng xuất"
            >
              <LogOut size={17} />
            </button>
          </div>
        </aside>
        <div className="workspace-body">
          <header className="topbar">
            <div className="topbar-right">
              <ServerStatus />
              <span className="topbar-divider" />
              <span className="today">
                {new Date().toLocaleDateString("vi-VN", {
                  day: "2-digit",
                  month: "long",
                  year: "numeric",
                })}
              </span>
              <div className="avatar small">AD</div>
            </div>
          </header>
          <main id="main" tabIndex={-1}>
            <div className="page-heading">
              <div>
                <h1>
                  {page.label}{" "}
                  {data?.overview.demo_mode && (
                    <span className="pill warning">Dữ liệu demo</span>
                  )}
                </h1>
                <p>{page.description}</p>
              </div>
              <div className="heading-actions">
                <button
                  className="button secondary"
                  onClick={refresh}
                  disabled={busy}
                >
                  <RefreshCw size={14} className={busy ? "animate-spin" : ""} />
                  Làm mới
                </button>
                {primaryAction}
              </div>
            </div>
            {error && (
              <div className="error-banner" role="alert">
                {error}
                <button className="text-button ml-3" onClick={refresh}>
                  Thử lại
                </button>
              </div>
            )}
            <div aria-busy={busy}>
              {!data ? (
                error && !busy ? (
                  <Empty
                    title="Chưa tải được cửa hàng"
                    description="Kiểm tra kết nối rồi nhấn Làm mới để thử lại."
                  />
                ) : (
                  <div role="status" aria-label="Đang tải dữ liệu cửa hàng">
                    <Skeleton lines={5} />
                  </div>
                )
              ) : (
                <>
                  {view === "overview" && (
                    <>
                      <div className="stat-grid">
                        <Stat
                          label="Tổng doanh thu"
                          value={money(data.overview.stats.revenue)}
                          note={`${number(data.overview.stats.orders)} đơn hàng đã tạo`}
                          icon={CreditCard}
                        />
                        <Stat
                          label="Tài nguyên sẵn có"
                          value={number(stock)}
                          note={`Trong ${number(products.length)} sản phẩm`}
                          icon={Boxes}
                        />
                        <Stat
                          label="Cần đối soát"
                          value={number(data.overview.stats.payment_issues)}
                          note="Giao dịch cần đối soát"
                          icon={ShieldAlert}
                        />
                        <Stat
                          label="Khách hàng"
                          value={number(data.overview.stats.users)}
                          note="Đã tương tác với bot"
                          icon={Users}
                        />
                      </div>
                      <div className="overview-grid">
                        <RevenueChart
                          daily={data.overview.daily}
                          chart={data.overview.chart}
                          period={revenuePeriod}
                          changePeriod={setRevenuePeriod}
                        />
                        <section className="panel">
                          <div className="panel-header">
                            <div>
                              <h2>Thao tác nhanh</h2>
                              <p>Mọi việc thường ngày, trong tầm tay.</p>
                            </div>
                            <Sparkles
                              size={17}
                              className="text-emerald-700/50"
                            />
                          </div>
                          <div className="quick-list">
                            <Quick
                              icon={ArrowDownToLine}
                              title="Bổ sung kho tài nguyên"
                              description="Nhập hàng từ file TXT"
                              click={() =>
                                products.length
                                  ? upload()
                                  : setModal({ type: "product" })
                              }
                            />
                            <Quick
                              icon={ShieldAlert}
                              title="Đối soát giao dịch"
                              description={`${number(data.overview.stats.payment_issues)} giao dịch cần kiểm tra`}
                              click={() => {
                                setTransactionStatus("review");
                                setTransactionOffset(0);
                                go("transactions");
                              }}
                            />
                          </div>
                        </section>
                      </div>
                      <section className="panel">
                        <div className="panel-header">
                          <div>
                            <h2>Sản phẩm trong cửa hàng</h2>
                            <p>Theo dõi tồn kho và tình trạng bán hàng.</p>
                          </div>
                          <button
                            className="text-button"
                            onClick={() => go("products")}
                          >
                            Xem tất cả <ArrowRight size={13} />
                          </button>
                        </div>
                        {products.length ? (
                          <ProductTable
                            products={products.slice(0, 5)}
                            edit={edit}
                            upload={upload}
                            remove={remove}
                          />
                        ) : (
                          <Empty
                            title="Cửa hàng đang chờ sản phẩm đầu tiên"
                            description="Tạo sản phẩm rồi nhập tài khoản vào kho để bắt đầu."
                            action={
                              <CreateButton
                                click={() => setModal({ type: "product" })}
                              />
                            }
                          />
                        )}
                      </section>
                    </>
                  )}
                  {(view === "products" || view === "inventory") && (
                    <>
                      {view === "inventory" && (
                        <>
                          <div className="stock-summary">
                            <div className="panel">
                              <span>Tổng tài khoản sẵn có</span>
                              <strong>{number(stock)}</strong>
                            </div>
                            <div className="panel">
                              <span>Sản phẩm có hàng</span>
                              <strong>
                                {number(
                                  products.filter((p) => p.stock > 0).length,
                                )}
                              </strong>
                            </div>
                            <div className="panel">
                              <span>Sản phẩm hết hàng</span>
                              <strong>
                                {number(
                                  products.filter((p) => p.stock === 0).length,
                                )}
                              </strong>
                            </div>
                          </div>
                          <Notice>
                            Nhập file <strong>TXT UTF-8</strong>, mỗi tài khoản
                            một dòng theo định dạng của sản phẩm. Hệ thống tự bỏ
                            qua tài khoản trùng trong cùng sản phẩm.
                          </Notice>
                        </>
                      )}
                      <div className="toolbar">
                        <div className="search-field">
                          <Search size={16} />
                          <input
                            aria-label="Tìm sản phẩm"
                            placeholder="Tìm theo tên, mã hoặc loại sản phẩm…"
                            value={search}
                            onChange={(e) => setSearch(e.target.value)}
                          />
                        </div>
                        <div
                          className="tabs"
                          role="group"
                          aria-label="Lọc sản phẩm"
                        >
                          {[
                            ["all", "Tất cả"],
                            ["active", "Đang bán"],
                            ["hidden", "Đang ẩn"],
                            ["empty", "Hết hàng"],
                          ].map(([value, label]) => (
                            <button
                              key={value}
                              className={filter === value ? "selected" : ""}
                              aria-pressed={filter === value}
                              onClick={() => setFilter(value)}
                            >
                              {label}
                            </button>
                          ))}
                        </div>
                      </div>
                      <section className="panel">
                        <div className="panel-header">
                          <div>
                            <h2>
                              {view === "inventory"
                                ? "Tồn kho theo sản phẩm"
                                : "Danh mục sản phẩm"}
                            </h2>
                            <p>
                              {number(filtered.length)} sản phẩm
                              {search
                                ? ` khớp với “${search}”`
                                : " trong danh sách"}
                            </p>
                          </div>
                        </div>
                        {filtered.length ? (
                          <ProductTable
                            products={filtered}
                            inventory={view === "inventory"}
                            showStockUnit={view !== "products"}
                            edit={edit}
                            upload={upload}
                            remove={remove}
                          />
                        ) : (
                          <Empty
                            title={
                              products.length
                                ? "Không tìm thấy sản phẩm"
                                : "Chưa có sản phẩm"
                            }
                            description={
                              products.length
                                ? "Thử từ khóa khác hoặc thay đổi bộ lọc."
                                : "Thêm sản phẩm đầu tiên để bắt đầu quản lý kho."
                            }
                            action={
                              !products.length && (
                                <CreateButton
                                  click={() => setModal({ type: "product" })}
                                />
                              )
                            }
                          />
                        )}
                      </section>
                    </>
                  )}
                  {view === "transactions" && (
                    <Transactions
                      data={data.transactions}
                      ready={data.transactionKey === transactionKey}
                      busy={busy}
                      status={transactionStatus}
                      query={transactionQuery}
                      offset={data.transactionOffset}
                      changeStatus={(status) => {
                        setTransactionStatus(status);
                        setTransactionOffset(0);
                      }}
                      changeQuery={setTransactionQuery}
                      changeOffset={setTransactionOffset}
                      open={(transaction) =>
                        setModal({ type: "transaction", transaction })
                      }
                    />
                  )}
                  {view === "settings" && (
                    <>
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
                            <Setting
                              label="Tên cửa hàng"
                              value={data.overview.shop_name}
                            />
                            <Setting
                              label="Môi trường"
                              value={data.overview.settings.environment}
                            />
                            <Setting
                              label="Địa chỉ API"
                              value={data.overview.settings.api_base_url}
                            />
                            <Setting
                              label="Quản trị viên hiện tại"
                              value={`Telegram ID ${data.overview.admin_id}`}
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
                                  className={`pill ${data.overview.settings.pay2s_enabled ? "" : "muted"}`}
                                >
                                  {data.overview.settings.pay2s_enabled
                                    ? "Đang bật"
                                    : "Đang tắt"}
                                </span>
                              }
                            />
                            <Setting
                              label="Nạp tiền thủ công"
                              value={
                                data.overview.settings.manual_topups_enabled
                                  ? "Đang bật"
                                  : "Đang tắt"
                              }
                            />
                            <Setting
                              label="Nạp USDT (BEP-20)"
                              value={
                                <span
                                  className={`pill ${data.overview.settings.usdt_bep20_enabled && data.overview.settings.usdt_bep20_wallet ? "" : "muted"}`}
                                >
                                  {data.overview.settings.usdt_bep20_enabled &&
                                  data.overview.settings.usdt_bep20_wallet
                                    ? "Đang bật"
                                    : "Đang tắt"}
                                </span>
                              }
                            />
                            <Setting
                              label="Tỷ giá USDT"
                              value={money(
                                data.overview.settings.usdt_vnd_rate ?? 26000,
                              )}
                            />
                            <Setting
                              label="Số đơn xử lý đồng thời"
                              value={
                                data.overview.settings.max_concurrent_orders
                              }
                            />
                            <Setting
                              label="Giới hạn file xuất"
                              value={`${data.overview.settings.order_max_export_mb} MB`}
                            />
                            <Setting
                              label="Giới hạn nhập TXT"
                              value="2 MB / 5.000 tài khoản"
                            />
                          </div>
                        </section>
                      </div>
                      <BankSettingsPanel
                        settings={data.overview.settings}
                        save={async (body) => {
                          await api("/settings/bank", {
                            method: "PATCH",
                            body: JSON.stringify(body),
                          });
                          success("Đã lưu cấu hình nạp ngân hàng.");
                        }}
                      />
                      <UsdtSettingsPanel
                        settings={data.overview.settings}
                        save={async (body) => {
                          await api("/settings", {
                            method: "PATCH",
                            body: JSON.stringify(body),
                          });
                          success("Đã lưu cấu hình USDT BEP-20.");
                        }}
                      />
                      <p className="settings-note">
                        Thông tin nhận nạp được lưu và áp dụng ngay trên bot.
                        Token bot và khóa webhook vẫn được quản lý qua cấu hình
                        dịch vụ, không hiển thị trên trang này.
                      </p>
                    </>
                  )}
                </>
              )}
            </div>
            <footer className="page-footer">
              <span>
                <span className="dot" />
                {data?.overview.demo_mode
                  ? "Dữ liệu giả để kiểm tra UI"
                  : "Dữ liệu thực từ cửa hàng"}
              </span>
              <span>
                {updated
                  ? `Cập nhật lúc ${updated.toLocaleTimeString("vi-VN")}`
                  : "Đang kết nối…"}
              </span>
            </footer>
          </main>
        </div>
      </div>
      {modal?.type === "product" && (
        <ProductForm
          product={modal.product}
          save={saveProduct}
          close={() => setModal(undefined)}
        />
      )}
      {modal?.type === "delete-product" && (
        <DeleteProductForm
          product={modal.product}
          close={() => setModal(undefined)}
          remove={async () => {
            await api(`/products/${modal.product.id}`, { method: "DELETE" });
            setData(
              (current) =>
                current && {
                  ...current,
                  products: current.products.filter(
                    (p) => p.id !== modal.product.id,
                  ),
                },
            );
            success("Đã xóa sản phẩm.");
          }}
        />
      )}
      {modal?.type === "import" && (
        <ImportForm
          products={modal.products}
          selected={modal.product}
          save={importStock}
          close={() => setModal(undefined)}
        />
      )}
      {modal?.type === "transaction" && (
        <TransactionDialog
          transaction={modal.transaction}
          api={api}
          close={() => setModal(undefined)}
          complete={success}
        />
      )}
      {toast && (
        <div className="toast" role="status">
          {toast}
        </div>
      )}
    </>
  );
}

function Stat({
  label,
  value,
  note,
  icon: Icon,
}: {
  label: string;
  value: string;
  note: string;
  icon: LucideIcon;
}) {
  return (
    <div className="stat-card">
      <div className="stat-top">
        <span>{label}</span>
        <span className="stat-icon">
          <Icon size={17} />
        </span>
      </div>
      <div className="stat-value">{value}</div>
      <div className="stat-foot">{note}</div>
    </div>
  );
}
function Quick({
  icon: Icon,
  title,
  description,
  click,
}: {
  icon: LucideIcon;
  title: string;
  description: string;
  click: () => void;
}) {
  return (
    <button className="quick-item" onClick={click}>
      <span className="quick-icon">
        <Icon size={17} />
      </span>
      <div>
        <strong>{title}</strong>
        <small>{description}</small>
      </div>
      <span>
        <ChevronRight size={14} />
      </span>
    </button>
  );
}
function Notice({ children, amber }: { children: ReactNode; amber?: boolean }) {
  return (
    <div className={`notice ${amber ? "amber" : ""}`}>
      <CircleHelp size={18} className="shrink-0 mt-0.5" />
      <div>{children}</div>
    </div>
  );
}
function Setting({ label, value }: { label: string; value: ReactNode }) {
  return (
    <div className="settings-row">
      <span>{label}</span>
      <strong>{value}</strong>
    </div>
  );
}

function UsdtSettingsPanel({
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
            setFormError(message(error));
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
                onChange={(e) => setWallet(e.target.value)}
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
                onChange={(e) => setRate(e.target.value)}
              />
            </div>
          </div>
          <label className="switch-label" htmlFor="usdt-enabled">
            <span>Cho phép khách hàng nạp tiền qua USDT (BEP-20)</span>
            <input
              id="usdt-enabled"
              type="checkbox"
              checked={enabled}
              onChange={(e) => setEnabled(e.target.checked)}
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
