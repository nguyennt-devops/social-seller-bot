import { navigation, currentView, viewPath } from "./lib/navigation";
import {
  StatisticCard,
  QuickAction,
  InformationNotice,
} from "./features/dashboard/OverviewWidgets";
import SettingsView from "./pages/SettingsPage";
import Announcements from "./pages/AnnouncementsPage";
import Customers from "./pages/CustomersPage";
import Orders from "./pages/OrdersPage";
import { useCallback, useEffect, useRef, useState } from "react";

import {
  ArrowDownToLine,
  ArrowRight,
  Boxes,
  CreditCard,
  LogOut,
  Plus,
  RefreshCw,
  Search,
  ShieldAlert,
  Sparkles,
  Users,
} from "lucide-react";
import ServerStatus from "./pages/ServerStatusPage";

import RevenueChart from "./features/dashboard/RevenueChart";
import Transactions, { TransactionDialog } from "./pages/TransactionsPage";
import {
  ApiError,
  downloadAdminFile,
  request,
  restoreAdminSession,
  verifyAdmin,
} from "./lib/apiClient";
import {
  getErrorMessage,
  formatMoney,
  formatNumber,
  formatTitleCase,
} from "./lib/formatters";
import { Login } from "./features/auth/LoginForm";
import { CreateButton, Empty, Skeleton } from "./components/Common";
import {
  ClearStockForm,
  DeleteProductForm,
  ExportStockForm,
  ImportForm,
  ProductForm,
  ProductTable,
} from "./features/products/ProductForms";
import type {
  Overview,
  RevenuePeriod,
  Product,
  Transaction,
  TransactionsData,
  TransactionStatus,
  View,
} from "./lib/types";

type ModalState =
  | { type: "product"; product?: Product }
  | { type: "delete-product"; product: Product }
  | { type: "clear-stock"; product: Product }
  | { type: "export-stock"; product: Product }
  | { type: "import"; product?: Product; products: Product[] }
  | { type: "transaction"; transaction: Transaction };
type DashboardSnapshot = {
  overview: Overview;
  products: Product[];
  transactions: TransactionsData;
  transactionKey: string;
  transactionOffset: number;
  transactionPageSize: number;
};
export default function App() {
  const [authenticated, setAuthenticated] = useState(false),
    [view, setView] = useState<View>(currentView);
  const [restoring, setRestoring] = useState(true),
    [restoreError, setRestoreError] = useState(""),
    [restoreVersion, setRestoreVersion] = useState(0);
  const [data, setData] = useState<DashboardSnapshot>(),
    [error, setError] = useState(""),
    [busy, setBusy] = useState(false);
  const [version, setVersion] = useState(0),
    [updated, setUpdated] = useState<Date>();
  const [transactionOffset, setTransactionOffset] = useState(0);
  const [transactionPageSize, setTransactionPageSize] = useState(20);
  const [revenuePeriod, setRevenuePeriod] = useState<RevenuePeriod>("7days");
  const [transactionStatus, setTransactionStatus] =
    useState<TransactionStatus>("all");
  const [transactionQuery, setTransactionQuery] = useState("");
  const [appliedQuery, setAppliedQuery] = useState("");
  const transactionKey = JSON.stringify([
    transactionStatus,
    appliedQuery,
    transactionOffset,
    transactionPageSize,
  ]);
  const foregroundVersion = useRef<number>(-1);
  const [modal, setModal] = useState<ModalState>(),
    [toast, setToast] = useState("");
  const [search, setSearch] = useState(""),
    [filter, setFilter] = useState("all");
  const [pendingVisibility, setPendingVisibility] = useState<number[]>([]);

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
      ? `Seller · ${formatTitleCase(navigation.find((item) => item.id === view)!.label)}`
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
    setTransactionPageSize(20);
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
      setToast(getErrorMessage(error));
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
        else setRestoreError(getErrorMessage(error));
      })
      .finally(() => {
        if (!controller.signal.aborted) setRestoring(false);
      });
    return () => controller.abort();
  }, [clearSession, restoreVersion]);
  const api = useCallback(
    async <ResponseBody,>(
      path: string,
      options?: RequestInit,
    ): Promise<ResponseBody> => {
      try {
        return await request<ResponseBody>(path, options);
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
    let active: symbol | undefined;
    let timer: number | undefined;
    let failures = 0;
    const available = () => !document.hidden && navigator.onLine;
    setError(
      navigator.onLine
        ? ""
        : "Mất kết nối mạng. Dữ liệu sẽ tự cập nhật khi kết nối trở lại.",
    );

    async function load(foreground = false) {
      if (disposed || active || !available()) return;
      window.clearTimeout(timer);
      const token = Symbol();
      active = token;
      const current = () => !disposed && active === token;
      if (foreground) setBusy(true);
      try {
        const [overview, products, transactions] = await Promise.all([
          api<Overview>(`/overview?period=${revenuePeriod}`),
          api<{ items: Product[] }>("/products"),
          api<TransactionsData>(
            `/transactions?offset=${transactionOffset}&limit=${transactionPageSize}&status=${transactionStatus}&q=${encodeURIComponent(appliedQuery)}`,
          ),
        ]);
        if (!current()) return;
        // Another admin can resolve the last exceptions on this page.
        if (transactionOffset > 0 && !transactions.items.length) {
          setTransactionOffset(
            Math.max(
              0,
              Math.floor((transactions.total - 1) / transactionPageSize) *
                transactionPageSize,
            ),
          );
          return;
        }
        setData({
          overview,
          products: products.items,
          transactions,
          transactionKey,
          transactionOffset,
          transactionPageSize,
        });
        setUpdated(new Date());
        setError("");
        failures = 0;
      } catch (error) {
        if (!current()) return;
        failures += 1;
        setError(getErrorMessage(error));
      } finally {
        if (current()) {
          active = undefined;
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
      active = undefined;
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
      active = undefined;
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
    transactionPageSize,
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
  function navigateToView(next: View) {
    if (location.pathname !== viewPath(next) || location.hash) {
      history.pushState(null, "", `${viewPath(next)}${location.search}`);
    }
    setView(next);
    setModal(undefined);
  }
  const edit = (product: Product) => setModal({ type: "product", product });
  const remove = (product: Product) =>
    setModal({ type: "delete-product", product });
  const clearStock = (product: Product) =>
    setModal({ type: "clear-stock", product });
  const downloadStock = (product: Product) =>
    setModal({ type: "export-stock", product });
  const upload = (product?: Product) =>
    setModal({ type: "import", product, products: data?.products ?? [] });
  async function exportStock(
    product: Product,
    quantity: number | null,
    remove: boolean,
  ) {
    try {
      const exported = await downloadAdminFile(
        `/products/${product.id}/inventory/export`,
        `kho-${product.id}.txt`,
        {
          method: "POST",
          body: JSON.stringify({ quantity, remove }),
        },
      );
      const count = exported ?? quantity ?? product.stock;
      success(
        remove
          ? `Đã tải và xóa ${formatNumber(count)} tài khoản khỏi kho.`
          : `Đã tải ${formatNumber(count)} tài khoản chưa bán.`,
      );
    } catch (error) {
      if (error instanceof ApiError && [401, 403].includes(error.status)) {
        clearSession();
        setToast("Phiên quản trị đã kết thúc. Vui lòng đăng nhập lại.");
        return;
      }
      throw error;
    }
  }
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
  async function toggleProductVisibility(product: Product) {
    const active = !product.active;
    setPendingVisibility((pending) => [...pending, product.id]);
    try {
      const updated = await api<Product>(`/products/${product.id}`, {
        method: "PATCH",
        body: JSON.stringify({ active }),
      });
      setData(
        (current) =>
          current && {
            ...current,
            products: current.products.map((item) =>
              item.id === product.id
                ? { ...item, active: updated.active }
                : item,
            ),
          },
      );
      setToast(updated.active ? "Đã hiện sản phẩm." : "Đã ẩn sản phẩm.");
      refresh();
    } catch (error) {
      if (!(error instanceof ApiError && [401, 403].includes(error.status)))
        setToast(getErrorMessage(error));
    } finally {
      setPendingVisibility((pending) =>
        pending.filter((id) => id !== product.id),
      );
    }
  }
  async function importStock(
    source: File | string,
    product: Product,
    notify: boolean,
  ) {
    const result = await api<{ added: number; skipped: number }>(
      `/products/${product.id}/inventory${notify ? "?notify=always" : ""}`,
      {
        method: "POST",
        body: source,
        headers: {
          "Content-Type": "text/plain; charset=utf-8",
          "X-Product-Format": product.format,
        },
      },
    );
    success(
      `Đã nhập ${formatNumber(result.added)} tài khoản · Bỏ qua ${formatNumber(result.skipped)} tài khoản trùng.`,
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
                onClick={() =>
                  setRestoreVersion((currentValue) => currentValue + 1)
                }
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
    (product) =>
      `${product.name} ${product.id} ${product.product_type}`
        .toLocaleLowerCase("vi")
        .includes(search.toLocaleLowerCase("vi")) &&
      (filter === "all" ||
        (filter === "active" && !!product.active) ||
        (filter === "hidden" && !product.active) ||
        (filter === "empty" && product.stock === 0)),
  );
  const stock = products.reduce((sum, product) => sum + product.stock, 0);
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
        onClick={(event) => {
          event.preventDefault();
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
                  navigateToView(id);
                }}
                className={view === id ? "active" : ""}
                aria-current={view === id ? "page" : undefined}
                aria-label={label}
                title={formatTitleCase(label)}
              >
                <Icon size={19} />
                <span className="nav-text">{label}</span>
                {id === "transactions" && !!stats?.payment_issues && (
                  <span className="nav-badge">
                    {formatNumber(stats.payment_issues)}
                  </span>
                )}
              </a>
            ))}
          </nav>
          <div className="sidebar-note">
            <Sparkles className="note-icon" size={20} />
            <strong>Đồng bộ cùng bot</strong>
            <p>Thay đổi trên web được lưu trực tiếp vào cửa hàng Telegram.</p>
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
                <h1>{page.label}</h1>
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
                        <StatisticCard
                          label="Tổng doanh thu"
                          value={formatMoney(data.overview.stats.revenue)}
                          note={`${formatNumber(data.overview.stats.orders)} đơn hàng đã tạo`}
                          icon={CreditCard}
                        />
                        <StatisticCard
                          label="Tài nguyên sẵn có"
                          value={formatNumber(stock)}
                          note={`Trong ${formatNumber(products.length)} sản phẩm`}
                          icon={Boxes}
                        />
                        <StatisticCard
                          label="Cần đối soát"
                          value={formatNumber(
                            data.overview.stats.payment_issues,
                          )}
                          note="Giao dịch cần đối soát"
                          icon={ShieldAlert}
                        />
                        <StatisticCard
                          label="Khách hàng"
                          value={formatNumber(data.overview.stats.users)}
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
                            <QuickAction
                              icon={ArrowDownToLine}
                              title="Bổ sung kho tài nguyên"
                              description="Nhập hàng từ file TXT"
                              click={() =>
                                products.length
                                  ? upload()
                                  : setModal({ type: "product" })
                              }
                            />
                            <QuickAction
                              icon={ShieldAlert}
                              title="Đối soát giao dịch"
                              description={`${formatNumber(data.overview.stats.payment_issues)} giao dịch cần kiểm tra`}
                              click={() => {
                                setTransactionStatus("review");
                                setTransactionOffset(0);
                                navigateToView("transactions");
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
                            onClick={() => navigateToView("products")}
                          >
                            Xem tất cả <ArrowRight size={13} />
                          </button>
                        </div>
                        {products.length ? (
                          <ProductTable
                            products={products.slice(0, 5)}
                            edit={edit}
                            upload={upload}
                            download={downloadStock}
                            clearStock={clearStock}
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
                              <strong>{formatNumber(stock)}</strong>
                            </div>
                            <div className="panel">
                              <span>Sản phẩm có hàng</span>
                              <strong>
                                {formatNumber(
                                  products.filter(
                                    (product) => product.stock > 0,
                                  ).length,
                                )}
                              </strong>
                            </div>
                            <div className="panel">
                              <span>Sản phẩm hết hàng</span>
                              <strong>
                                {formatNumber(
                                  products.filter(
                                    (product) => product.stock === 0,
                                  ).length,
                                )}
                              </strong>
                            </div>
                          </div>
                          <InformationNotice>
                            Nhập file <strong>TXT UTF-8</strong>, mỗi tài khoản
                            một dòng theo định dạng của sản phẩm. Hệ thống tự bỏ
                            qua tài khoản trùng trong cùng sản phẩm.
                          </InformationNotice>
                        </>
                      )}
                      <div className="toolbar">
                        <div className="search-field">
                          <Search size={16} />
                          <input
                            aria-label="Tìm sản phẩm"
                            placeholder="Tìm theo tên, mã hoặc loại sản phẩm…"
                            value={search}
                            onChange={(event) => setSearch(event.target.value)}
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
                              {formatNumber(filtered.length)} sản phẩm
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
                            visibility={
                              view === "products"
                                ? {
                                    toggle: toggleProductVisibility,
                                    pending: pendingVisibility,
                                  }
                                : undefined
                            }
                            edit={edit}
                            upload={upload}
                            download={downloadStock}
                            clearStock={clearStock}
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
                  {view === "orders" && (
                    <Orders
                      api={api}
                      refreshVersion={version}
                    />
                  )}
                  {view === "customers" && (
                    <Customers
                      api={api}
                      refreshVersion={version}
                      onBalanceAdjusted={(message) => {
                        setToast(message);
                        refresh();
                      }}
                    />
                  )}
                  {view === "transactions" && (
                    <Transactions
                      data={data.transactions}
                      ready={data.transactionKey === transactionKey}
                      busy={busy}
                      status={transactionStatus}
                      query={transactionQuery}
                      offset={data.transactionOffset}
                      pageSize={data.transactionPageSize}
                      changePageSize={(pageSize) => {
                        setTransactionPageSize(pageSize);
                        setTransactionOffset(0);
                      }}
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
                  {view === "announcements" && (
                    <Announcements
                      api={api}
                      refreshVersion={version}
                    />
                  )}
                  {view === "settings" && (
                    <>
                      <SettingsView
                        overview={data.overview}
                        saveBankSettings={async (body) => {
                          await api("/settings/bank", {
                            method: "PATCH",
                            body: JSON.stringify(body),
                          });
                          success("Đã lưu cấu hình nạp ngân hàng.");
                        }}
                        saveUsdtSettings={async (body) => {
                          await api("/settings", {
                            method: "PATCH",
                            body: JSON.stringify(body),
                          });
                          success("Đã lưu cấu hình USDT BEP-20.");
                        }}
                      />
                    </>
                  )}
                </>
              )}
            </div>
            <footer className="page-footer">
              <span>
                <span className="dot" />
                Dữ liệu thực từ cửa hàng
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
                    (product) => product.id !== modal.product.id,
                  ),
                },
            );
            success("Đã xóa sản phẩm.");
          }}
        />
      )}
      {modal?.type === "clear-stock" && (
        <ClearStockForm
          product={modal.product}
          close={() => setModal(undefined)}
          clear={async () => {
            const result = await api<{ deleted: number }>(
              `/products/${modal.product.id}/inventory`,
              { method: "DELETE" },
            );
            success(
              `Đã xóa ${formatNumber(result.deleted)} tài khoản chưa bán.`,
            );
          }}
          clearByKeys={async (keys) => {
            const result = await api<{
              deleted: number;
              requested: number;
              not_found: number;
            }>(`/products/${modal.product.id}/inventory/delete`, {
              method: "POST",
              body: JSON.stringify({ keys }),
            });
            success(
              result.deleted > 0
                ? result.not_found > 0
                  ? `Đã xóa ${formatNumber(result.deleted)} tài khoản · Không tìm thấy ${formatNumber(result.not_found)} mục.`
                  : `Đã xóa ${formatNumber(result.deleted)} tài khoản chưa bán.`
                : "Không tìm thấy tài khoản nào khớp trong kho chưa bán.",
            );
          }}
        />
      )}
      {modal?.type === "export-stock" && (
        <ExportStockForm
          product={modal.product}
          close={() => setModal(undefined)}
          exportStock={(quantity, remove) =>
            exportStock(modal.product, quantity, remove)
          }
        />
      )}
      {modal?.type === "import" && data && (
        <ImportForm
          products={modal.products}
          selected={modal.product}
          maxFileMb={data.overview.settings.inventory_import_max_mb}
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
