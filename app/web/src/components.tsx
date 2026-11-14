import { useEffect, useRef, useState } from "react";
import type { FormEvent, ReactNode } from "react";
import {
  ArrowDownToLine,
  Check,
  Eye,
  EyeOff,
  FileUp,
  KeyRound,
  LoaderCircle,
  Package,
  PackagePlus,
  Pencil,
  Plus,
  ShieldCheck,
  Trash2,
  X,
} from "lucide-react";
import { message, money, number } from "./api";
import type { Product } from "./types";

export function Login({
  onLogin,
}: {
  onLogin: (key: string) => Promise<void>;
}) {
  const [key, setKey] = useState(""),
    [error, setError] = useState(""),
    [busy, setBusy] = useState(false),
    [visible, setVisible] = useState(false);
  const submitting = useRef(false);
  async function submit(event: FormEvent) {
    event.preventDefault();
    if (submitting.current) return;
    submitting.current = true;
    setError("");
    setBusy(true);
    try {
      await onLogin(key.trim());
    } catch (error) {
      setError(message(error));
      setKey("");
    } finally {
      submitting.current = false;
      setBusy(false);
    }
  }
  return (
    <main className="auth-screen">
      <section className="auth-card" aria-labelledby="auth-title">
        <div className="auth-emblem">
          <ShieldCheck size={27} />
        </div>
        <span className="eyebrow">Cổng quản trị</span>
        <h1 id="auth-title">Bot Manager</h1>
        <p className="auth-description">
          Xác minh API key để truy cập không gian quản lý bot.
        </p>
        <form onSubmit={submit} aria-busy={busy}>
          <label htmlFor="admin-key">API key</label>
          <div className="password-field">
            <input
              id="admin-key"
              type={visible ? "text" : "password"}
              value={key}
              onChange={(e) => {
                setKey(e.target.value);
                setError("");
              }}
              placeholder="Nhập API key của bạn"
              aria-invalid={!!error}
              aria-describedby={error ? "auth-error" : undefined}
              required
              autoComplete="current-password"
              spellCheck={false}
              disabled={busy}
            />
            <button
              type="button"
              className="password-toggle"
              onClick={() => setVisible((v) => !v)}
              aria-label={visible ? "Ẩn khóa đã nhập" : "Hiện khóa đã nhập"}
              aria-pressed={visible}
              disabled={busy}
            >
              {visible ? <EyeOff size={17} /> : <Eye size={17} />}
            </button>
          </div>
          {error && (
            <div className="auth-error" id="auth-error" role="alert">
              <strong>Truy cập bị chặn</strong>
              <p>{error}</p>
            </div>
          )}
          <button
            className="button primary wide"
            disabled={busy || !key.trim()}
          >
            {busy ? (
              <>
                <LoaderCircle className="animate-spin" size={17} /> Đang xác
                minh…
              </>
            ) : (
              <>
                <KeyRound size={17} /> Xác Minh
              </>
            )}
          </button>
        </form>
        <div className="auth-policy">
          <ShieldCheck size={15} />
          <p>Chỉ quản trị viên được cấp quyền truy cập</p>
        </div>
      </section>
    </main>
  );
}

export function Skeleton({ lines = 3 }: { lines?: number }) {
  return (
    <div className="skeleton" aria-hidden="true">
      {Array.from({ length: lines }, (_, i) => (
        <span key={i} className="skeleton-line" />
      ))}
    </div>
  );
}

export function Empty({
  title,
  description,
  action,
}: {
  title: string;
  description: string;
  action?: ReactNode;
}) {
  return (
    <div className="empty">
      <div className="empty-icon">
        <Package size={23} />
      </div>
      <strong>{title}</strong>
      <p>{description}</p>
      {action}
    </div>
  );
}

export function ProductTable({
  products,
  inventory,
  showStockUnit = true,
  edit,
  upload,
  remove,
}: {
  products: Product[];
  inventory?: boolean;
  showStockUnit?: boolean;
  edit: (p: Product) => void;
  upload: (p: Product) => void;
  remove: (p: Product) => void;
}) {
  const toneFor = (p: Product) => {
    let hash = 0;
    const key = p.product_type || p.name;
    for (let i = 0; i < key.length; i += 1)
      hash = (hash * 31 + key.charCodeAt(i)) % 997;
    return hash % 4;
  };
  const lowStock = (p: Product) =>
    p.active !== 0 && p.stock > 0 && p.stock < 10;
  return (
    <div className="table-wrap">
      <table>
        <thead>
          <tr>
            <th>Sản phẩm</th>
            <th>{inventory ? "Định dạng tài khoản" : "Giá bán"}</th>
            <th>Tồn kho</th>
            <th>Trạng thái</th>
            <th className="product-actions-heading">Thao tác</th>
          </tr>
        </thead>
        <tbody>
          {products.map((p) => (
            <tr key={p.id}>
              <td data-label="Sản phẩm">
                <div className="product-cell">
                  <span className={`product-icon tone-${toneFor(p)}`}>
                    {p.name.charAt(0).toUpperCase()}
                  </span>
                  <div>
                    <strong>{p.name}</strong>
                    <small>
                      #{p.id} · {p.product_type}
                    </small>
                  </div>
                </div>
              </td>
              <td data-label={inventory ? "Định dạng tài khoản" : "Giá bán"}>
                {inventory ? (
                  <code className="format-cell">{p.format}</code>
                ) : (
                  <span className="price-cell">{money(p.price)}</span>
                )}
              </td>
              <td data-label="Tồn kho">
                <span
                  className={
                    p.stock === 0 ? "text-amber-600" : "text-slate-600"
                  }
                >
                  {number(p.stock)}
                  {showStockUnit && (
                    <>
                      {" "}
                      <span className="text-slate-400 text-[10px]">
                        tài khoản
                      </span>
                    </>
                  )}
                </span>
              </td>
              <td data-label="Trạng thái">
                <span
                  className={`pill ${!p.active ? "muted" : p.stock === 0 || lowStock(p) ? "warning" : ""}`}
                >
                  {!p.active
                    ? "Đang ẩn"
                    : p.stock === 0
                      ? "Hết hàng"
                      : lowStock(p)
                        ? "Sắp hết"
                        : "Đang bán"}
                </span>
              </td>
              <td data-label="Thao tác">
                <div className="row-actions">
                  <button
                    onClick={() => upload(p)}
                    className="icon-button"
                    title={`Nhập Kho ${p.name}`}
                    aria-label={`Nhập kho ${p.name}`}
                  >
                    <PackagePlus size={16} aria-hidden="true" />
                    <span className="action-label">Nhập kho</span>
                  </button>
                  <button
                    onClick={() => edit(p)}
                    className="icon-button"
                    title={`Chỉnh Sửa ${p.name}`}
                    aria-label={`Chỉnh sửa ${p.name}`}
                  >
                    <Pencil size={15} />
                    <span className="action-label">Chỉnh sửa</span>
                  </button>
                  <button
                    onClick={() => remove(p)}
                    className="icon-button delete-product-button"
                    title={`Xóa Sản Phẩm ${p.name}`}
                    aria-label={`Xóa sản phẩm ${p.name}`}
                  >
                    <Trash2 size={15} aria-hidden="true" />
                    <span className="action-label">Xóa</span>
                  </button>
                </div>
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

export function Modal({
  title,
  kicker,
  children,
  close,
  busy,
}: {
  title: string;
  kicker?: string;
  children: ReactNode;
  close: () => void;
  busy?: boolean;
}) {
  const ref = useRef<HTMLDialogElement>(null);
  useEffect(() => {
    const element = ref.current!;
    const previousOverflow = document.body.style.overflow;
    document.body.style.overflow = "hidden";
    if (!element.open) element.showModal();
    return () => {
      if (element.open) element.close();
      document.body.style.overflow = previousOverflow;
    };
  }, []);
  useEffect(() => {
    if (busy) return;
    const onKey = (event: KeyboardEvent) => {
      if (event.key === "Escape") close();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [close, busy]);
  return (
    <dialog
      ref={ref}
      aria-labelledby="modal-title"
      onCancel={(event) => {
        event.preventDefault();
        if (!busy) close();
      }}
    >
      <div className="modal-header">
        <div>
          {kicker && <span className="eyebrow">{kicker}</span>}
          <h2 id="modal-title">{title}</h2>
        </div>
        <button
          onClick={close}
          disabled={busy}
          className="icon-button"
          aria-label="Đóng"
        >
          <X size={18} />
        </button>
      </div>
      <div id="modal-content">{children}</div>
    </dialog>
  );
}

const DEFAULT_FORMAT =
  "Username|Password|TwoFA|Email|EmailPassword|RefreshToken|ClientId|EmailRecovery|PasswordRecovery";
export function DeleteProductForm({
  product,
  remove,
  close,
}: {
  product: Product;
  remove: () => Promise<void>;
  close: () => void;
}) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const submitting = useRef(false);
  async function submit(event: FormEvent) {
    event.preventDefault();
    if (submitting.current) return;
    submitting.current = true;
    setBusy(true);
    setError("");
    try {
      await remove();
    } catch (error) {
      setError(message(error));
      setBusy(false);
      submitting.current = false;
    }
  }
  return (
    <Modal title="Xóa sản phẩm" kicker="Sản phẩm" close={close} busy={busy}>
      <form onSubmit={submit}>
        <p>
          Xóa sản phẩm <strong>{product.name}</strong> khỏi danh sách quản lý và
          cửa hàng? Sản phẩm sẽ ngừng bán và không thể nhập thêm kho. Lịch sử
          đơn hàng đã mua vẫn được giữ lại.
        </p>
        {error && (
          <p className="error-text" role="alert">
            {error}
          </p>
        )}
        <div className="modal-footer">
          <button
            type="button"
            className="button secondary"
            disabled={busy}
            onClick={close}
            autoFocus
          >
            Hủy
          </button>
          <button className="button danger" disabled={busy}>
            {busy ? (
              <LoaderCircle size={16} className="animate-spin" />
            ) : (
              <Trash2 size={16} />
            )}
            Xác nhận xóa
          </button>
        </div>
      </form>
    </Modal>
  );
}

export function ProductForm({
  product,
  save,
  close,
}: {
  product?: Product;
  save: (body: object, id?: number) => Promise<void>;
  close: () => void;
}) {
  const [busy, setBusy] = useState(false),
    [error, setError] = useState(""),
    [format, setFormat] = useState(product?.format ?? DEFAULT_FORMAT);
  useEffect(() => {
    setFormat(product?.format ?? DEFAULT_FORMAT);
    setError("");
  }, [product?.id]);
  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    const rawFormat = String(form.get("format")).trim();
    const fields = rawFormat
      .split("|")
      .map((part) => part.trim())
      .filter(Boolean);
    if (fields.length < 2)
      return setError("Định dạng cần ít nhất 2 trường, cách nhau bằng dấu |.");
    if (!fields.some((field) => /^(username|email)$/i.test(field)))
      return setError("Định dạng cần có Username hoặc Email để nhập kho.");
    setBusy(true);
    setError("");
    const body = {
      price: Number(form.get("price")),
      product_type: String(form.get("product_type")),
      format: String(form.get("format")),
    };
    try {
      await save(
        product
          ? { ...body, active: form.get("active") === "on" }
          : {
              ...body,
              name: String(form.get("name")),
              description: String(form.get("description")),
            },
        product?.id,
      );
    } catch (error) {
      setError(message(error));
      setBusy(false);
    }
  }
  return (
    <Modal
      title={product ? "Chỉnh sửa sản phẩm" : "Thêm sản phẩm mới"}
      kicker="Sản phẩm"
      close={close}
      busy={busy}
    >
      <form onSubmit={submit}>
        <fieldset disabled={busy} className="border-0 p-0 m-0">
          <div className="form-field">
            <label htmlFor="product-name">Tên sản phẩm</label>
            <input
              id="product-name"
              name="name"
              defaultValue={product?.name}
              readOnly={!!product}
              className={product ? "readonly" : ""}
              placeholder="VD: Hotmail · Full access"
              maxLength={80}
              required
            />
          </div>
          {!product && (
            <div className="form-field">
              <label htmlFor="product-description">Mô tả</label>
              <textarea
                id="product-description"
                name="description"
                placeholder="Thông tin ngắn về sản phẩm…"
                maxLength={1000}
              />
            </div>
          )}
          <div className="form-grid">
            <div className="form-field">
              <label htmlFor="price">Giá bán (VNĐ)</label>
              <input
                id="price"
                name="price"
                type="number"
                min={1}
                max={10000000}
                step={1}
                defaultValue={product?.price}
                placeholder="25000"
                required
              />
            </div>
            <div className="form-field">
              <label htmlFor="product-type">Loại sản phẩm</label>
              <input
                id="product-type"
                name="product_type"
                defaultValue={product?.product_type ?? "default"}
                maxLength={80}
                required
              />
            </div>
          </div>
          <div className="form-field">
            <label htmlFor="product-format">Định dạng TXT</label>
            <textarea
              id="product-format"
              name="format"
              value={format}
              onChange={(e) => {
                setFormat(e.target.value);
                setError("");
              }}
              rows={3}
              className="font-mono text-xs"
              required
            />
            <p className="field-help">
              Các trường cách nhau bằng dấu |. Ví dụ:
              Email|Password|RefreshToken|ClientId. Cần Username hoặc Email để
              nhập kho.
            </p>
            <button
              type="button"
              className="button secondary"
              disabled={busy || format === DEFAULT_FORMAT}
              onClick={() => {
                setFormat(DEFAULT_FORMAT);
                setError("");
              }}
            >
              Dùng định dạng mẫu
            </button>
          </div>
          {product && (
            <label className="switch-label" htmlFor="active">
              Hiển thị sản phẩm trong cửa hàng
              <input
                id="active"
                name="active"
                type="checkbox"
                defaultChecked={!!product.active}
              />
            </label>
          )}
          {error && (
            <p className="error-text" role="alert">
              {error}
            </p>
          )}
          <div className="modal-footer">
            <button type="button" onClick={close} className="button secondary">
              Hủy
            </button>
            <button className="button primary">
              {busy ? (
                <LoaderCircle size={16} className="animate-spin" />
              ) : (
                <Check size={16} />
              )}
              {product ? "Lưu thay đổi" : "Tạo sản phẩm"}
            </button>
          </div>
        </fieldset>
      </form>
    </Modal>
  );
}

export function ImportForm({
  products,
  selected,
  save,
  close,
}: {
  products: Product[];
  selected?: Product;
  save: (file: File, product: Product) => Promise<void>;
  close: () => void;
}) {
  const [id, setId] = useState(selected?.id ?? products[0]?.id),
    [file, setFile] = useState<File>(),
    [error, setError] = useState(""),
    [busy, setBusy] = useState(false),
    [dragging, setDragging] = useState(false);
  const product = products.find((p) => p.id === id);
  function choose(file?: File) {
    setError("");
    setFile(undefined);
    if (!file) return;
    if (!file.name.toLowerCase().endsWith(".txt"))
      return setError("Vui lòng chọn file .txt.");
    if (file.size > 2 * 1024 * 1024) return setError("File TXT tối đa 2 MB.");
    setFile(file);
  }
  async function submit(event: FormEvent) {
    event.preventDefault();
    if (!file || !product)
      return setError("Vui lòng chọn sản phẩm và file TXT.");
    setBusy(true);
    setError("");
    try {
      await save(file, product);
    } catch (error) {
      setError(message(error));
      setBusy(false);
    }
  }
  return (
    <Modal
      title="Nhập tài nguyên vào kho"
      kicker="Kho hàng"
      close={close}
      busy={busy}
    >
      <form onSubmit={submit}>
        <fieldset disabled={busy} className="border-0 p-0 m-0">
          <label htmlFor="import-product">Chọn sản phẩm</label>
          <select
            id="import-product"
            value={id ?? ""}
            onChange={(e) => setId(Number(e.target.value))}
            required
          >
            {products.map((p) => (
              <option key={p.id} value={p.id}>
                #{p.id} · {p.name} — tồn {number(p.stock)}
              </option>
            ))}
          </select>
          {product && (
            <div className="format-box">
              <span>Định dạng đang áp dụng</span>
              <code>{product.format}</code>
            </div>
          )}
          <div
            className={`drop-zone ${dragging ? "dragging" : ""}`}
            onDragOver={(e) => {
              e.preventDefault();
              if (!busy) setDragging(true);
            }}
            onDragLeave={() => setDragging(false)}
            onDrop={(e) => {
              e.preventDefault();
              setDragging(false);
              if (!busy) choose(e.dataTransfer.files[0]);
            }}
          >
            <FileUp className="mx-auto" />
            <strong>Kéo thả file TXT vào đây</strong>
            <small>hoặc nhấn để chọn file · UTF-8 · Tối đa 2 MB</small>
            <input
              aria-label="Chọn file TXT"
              type="file"
              accept=".txt,text/plain"
              onChange={(e) => choose(e.target.files?.[0])}
            />
          </div>
          {file && (
            <div className="file-info flex items-center gap-2">
              <Check size={15} />
              {file.name} · {(file.size / 1024).toFixed(1)} KB
            </div>
          )}
          <p className="field-help">
            Mỗi tài khoản một dòng, không có tiêu đề. Tối đa 5.000 dòng mỗi lần
            nhập. Tài khoản trùng trong cùng sản phẩm được bỏ qua.
          </p>
          {error && (
            <p className="error-text" role="alert">
              {error}
            </p>
          )}
          <div className="modal-footer">
            <button type="button" className="button secondary" onClick={close}>
              Hủy
            </button>
            <button className="button primary" disabled={!file || !product}>
              {busy ? (
                <LoaderCircle size={16} className="animate-spin" />
              ) : (
                <ArrowDownToLine size={16} />
              )}
              Nhập vào kho
            </button>
          </div>
        </fieldset>
      </form>
    </Modal>
  );
}

export function Pager({
  offset,
  count,
  more,
  busy,
  total,
  change,
}: {
  offset: number;
  count: number;
  more: boolean;
  busy: boolean;
  total?: number;
  change: (offset: number) => void;
}) {
  const page = Math.floor(offset / 20) + 1;
  const pages =
    total !== undefined ? Math.max(1, Math.ceil(total / 20)) : undefined;
  return (
    <div className="pager">
      <span>
        {count ? `${offset + 1}–${offset + count}` : "0"} kết quả · 20 / trang
        {pages !== undefined && ` · Trang ${page} / ${pages}`}
      </span>
      <div>
        <button
          className="button secondary"
          disabled={!offset || busy}
          onClick={() => change(Math.max(0, offset - 20))}
        >
          Trước
        </button>
        <button
          className="button secondary"
          disabled={!more || busy}
          onClick={() => change(offset + 20)}
        >
          Tiếp
        </button>
      </div>
    </div>
  );
}

export function CreateButton({ click }: { click: () => void }) {
  return (
    <button className="button primary" onClick={click}>
      <Plus size={16} />
      Thêm sản phẩm
    </button>
  );
}
export function LoginHint() {
  return (
    <span className="flex items-center gap-2">
      <KeyRound size={14} />
      Lấy key bằng lệnh /admin trong Telegram.
    </span>
  );
}
