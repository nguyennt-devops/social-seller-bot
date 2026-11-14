import { useEffect, useRef, useState } from "react";
import type { FormEvent, ReactNode } from "react";
import {
  ArrowDownToLine,
  Check,
  FileUp,
  KeyRound,
  LoaderCircle,
  Package,
  PackagePlus,
  Pencil,
  Plus,
  ShieldCheck,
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
    [busy, setBusy] = useState(false);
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
        <span className="eyebrow">CỔNG QUẢN TRỊ</span>
        <h1 id="auth-title">Bot Manager</h1>
        <p className="auth-description">
          Xác minh API key để truy cập không gian quản lý bot.
        </p>
        <form onSubmit={submit} aria-busy={busy}>
          <label htmlFor="admin-key">API key</label>
          <input
            id="admin-key"
            type="password"
            value={key}
            onChange={(e) => {
              setKey(e.target.value);
              setError("");
            }}
            placeholder="Nhập API key của bạn"
            aria-invalid={!!error}
            aria-describedby={error ? "auth-error" : undefined}
            required
            autoComplete="off"
            spellCheck={false}
            disabled={busy}
          />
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
}: {
  products: Product[];
  inventory?: boolean;
  showStockUnit?: boolean;
  edit: (p: Product) => void;
  upload: (p: Product) => void;
}) {
  const max = Math.max(1, ...products.map((p) => p.stock));
  return (
    <div className="table-wrap">
      <table>
        <thead>
          <tr>
            <th>Sản phẩm</th>
            <th>{inventory ? "Định dạng tài khoản" : "Giá bán"}</th>
            <th>Tồn kho</th>
            <th>Trạng thái</th>
            <th className="w-24">Thao tác</th>
          </tr>
        </thead>
        <tbody>
          {products.map((p, i) => (
            <tr key={p.id}>
              <td data-label="Sản phẩm">
                <div className="product-cell">
                  <span className={`product-icon tone-${i % 4}`}>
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
                {inventory && (
                  <div className="inventory-progress">
                    <span style={{ width: `${(p.stock / max) * 100}%` }} />
                  </div>
                )}
              </td>
              <td data-label="Trạng thái">
                <span
                  className={`pill ${!p.active ? "muted" : p.stock === 0 ? "warning" : ""}`}
                >
                  {!p.active
                    ? "Đang ẩn"
                    : p.stock === 0
                      ? "Hết hàng"
                      : "Đang bán"}
                </span>
              </td>
              <td data-label="Thao tác">
                <div className="row-actions">
                  <button
                    onClick={() => upload(p)}
                    className="icon-button"
                    title={`Nhập kho ${p.name}`}
                    aria-label={`Nhập kho ${p.name}`}
                  >
                    <PackagePlus size={16} aria-hidden="true" />
                    <span className="action-label">Nhập kho</span>
                  </button>
                  <button
                    onClick={() => edit(p)}
                    className="icon-button"
                    title={`Chỉnh sửa ${p.name}`}
                    aria-label={`Chỉnh sửa ${p.name}`}
                  >
                    <Pencil size={15} />
                    <span className="action-label">Chỉnh sửa</span>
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
  children,
  close,
  busy,
}: {
  title: string;
  children: ReactNode;
  close: () => void;
  busy?: boolean;
}) {
  const ref = useRef<HTMLDialogElement>(null);
  useEffect(() => {
    const element = ref.current!;
    const previousOverflow = document.body.style.overflow;
    document.body.style.overflow = "hidden";
    element.showModal();
    return () => {
      element.close();
      document.body.style.overflow = previousOverflow;
    };
  }, []);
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
          <span className="eyebrow">QUẢN LÝ CỬA HÀNG</span>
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
    [error, setError] = useState("");
  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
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
              defaultValue={product?.format ?? DEFAULT_FORMAT}
              rows={2}
              className="font-mono text-xs"
              required
            />
            <p className="field-help">
              Các trường cách nhau bằng dấu |. Ví dụ:
              Email|Password|RefreshToken|ClientId. Cần Username hoặc Email để
              nhập kho.
            </p>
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
    <Modal title="Nhập tài nguyên vào kho" close={close} busy={busy}>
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
              <span>ĐỊNH DẠNG ĐANG ÁP DỤNG</span>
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
  change,
}: {
  offset: number;
  count: number;
  more: boolean;
  busy: boolean;
  change: (offset: number) => void;
}) {
  return (
    <div className="pager">
      <span>
        {count ? `${offset + 1}–${offset + count}` : "0"} kết quả · 20 / trang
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
