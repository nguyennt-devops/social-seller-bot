import { useEffect, useRef, useState } from "react";
import type { FormEvent } from "react";
import {
  ArrowDownToLine,
  Check,
  Download,
  Eye,
  EyeOff,
  FileUp,
  LoaderCircle,
  Package,
  PackageMinus,
  PackagePlus,
  Pencil,
  Trash2,
} from "lucide-react";
import { getErrorMessage, formatMoney, formatNumber } from "../../lib/formatters";
import type { Product } from "../../lib/types";

import { Modal } from "../../components/Modal";
import StyledSelect from "../../components/StyledSelect";
export function ProductTable({
  products,
  inventory,
  showStockUnit = true,
  visibility,
  edit,
  upload,
  download,
  clearStock,
  remove,
}: {
  products: Product[];
  inventory?: boolean;
  showStockUnit?: boolean;
  visibility?: { toggle: (product: Product) => void; pending: number[] };
  edit: (product: Product) => void;
  upload: (product: Product) => void;
  download: (product: Product) => void;
  clearStock: (product: Product) => void;
  remove: (product: Product) => void;
}) {
  const toneFor = (product: Product) => {
    let hash = 0;
    const key = product.product_type || product.name;
    for (let index = 0; index < key.length; index += 1)
      hash = (hash * 31 + key.charCodeAt(index)) % 997;
    return hash % 4;
  };
  const lowStock = (product: Product) =>
    product.active !== 0 && product.stock > 0 && product.stock < 10;
  return (
    <div className="table-wrap">
      <table>
        <thead>
          <tr>
            <th>Sản phẩm</th>
            <th>{inventory ? "Định dạng tài khoản" : "Giá bán"}</th>
            <th>Tồn kho</th>
            <th>Trạng thái</th>
            <th
              className={`product-actions-heading${visibility ? " with-visibility" : ""}`}
            >
              Thao tác
            </th>
          </tr>
        </thead>
        <tbody>
          {products.map((product) => (
            <tr key={product.id}>
              <td data-label="Sản phẩm">
                <div className="product-cell">
                  <span className={`product-icon tone-${toneFor(product)}`}>
                    {product.name.charAt(0).toUpperCase()}
                  </span>
                  <div>
                    <strong>{product.name}</strong>
                    <small>
                      #{product.id} · {product.product_type}
                    </small>
                  </div>
                </div>
              </td>
              <td data-label={inventory ? "Định dạng tài khoản" : "Giá bán"}>
                {inventory ? (
                  <code className="format-cell">{product.format}</code>
                ) : (
                  <span className="price-cell">
                    {formatMoney(product.price)}
                  </span>
                )}
              </td>
              <td data-label="Tồn kho">
                <span
                  className={
                    product.stock === 0 ? "text-amber-600" : "text-slate-600"
                  }
                >
                  {formatNumber(product.stock)}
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
                  className={`pill ${!product.active ? "muted" : product.stock === 0 || lowStock(product) ? "warning" : ""}`}
                >
                  {!product.active
                    ? "Đang ẩn"
                    : product.stock === 0
                      ? "Hết hàng"
                      : lowStock(product)
                        ? "Sắp hết"
                        : "Đang bán"}
                </span>
              </td>
              <td data-label="Thao tác">
                <div className="row-actions">
                  <button
                    onClick={() => upload(product)}
                    className="icon-button"
                    title={`Nhập Kho ${product.name}`}
                    aria-label={`Nhập kho ${product.name}`}
                  >
                    <PackagePlus size={16} aria-hidden="true" />
                    <span className="action-label">Nhập kho</span>
                  </button>
                  <button
                    onClick={() => download(product)}
                    className="icon-button"
                    title={`Tải Kho ${product.name}`}
                    aria-label={`Tải kho ${product.name}`}
                    disabled={product.stock === 0}
                  >
                    <Download size={16} aria-hidden="true" />
                    <span className="action-label">Tải kho</span>
                  </button>
                  <button
                    onClick={() => clearStock(product)}
                    className="icon-button delete-stock-button"
                    title={`Xóa Kho ${product.name}`}
                    aria-label={`Xóa kho ${product.name}`}
                    disabled={product.stock === 0}
                  >
                    <PackageMinus size={16} aria-hidden="true" />
                    <span className="action-label">Xóa kho</span>
                  </button>
                  <button
                    onClick={() => edit(product)}
                    className="icon-button"
                    title={`Chỉnh Sửa ${product.name}`}
                    aria-label={`Chỉnh sửa ${product.name}`}
                  >
                    <Pencil size={15} />
                    <span className="action-label">Chỉnh sửa</span>
                  </button>
                  {visibility && (
                    <button
                      onClick={() => visibility.toggle(product)}
                      className="icon-button"
                      title={`${product.active ? "Ẩn" : "Hiện"} sản phẩm ${product.name}`}
                      aria-label={`${product.active ? "Ẩn" : "Hiện"} sản phẩm ${product.name}`}
                      disabled={visibility.pending.includes(product.id)}
                    >
                      {product.active ? (
                        <EyeOff size={16} aria-hidden="true" />
                      ) : (
                        <Eye size={16} aria-hidden="true" />
                      )}
                      <span className="action-label">
                        {product.active ? "Ẩn" : "Hiện"}
                      </span>
                    </button>
                  )}
                  <button
                    onClick={() => remove(product)}
                    className="icon-button delete-product-button"
                    title={`Xóa Sản Phẩm ${product.name}`}
                    aria-label={`Xóa sản phẩm ${product.name}`}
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
      setError(getErrorMessage(error));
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

export function ClearStockForm({
  product,
  clear,
  clearByKeys,
  close,
}: {
  product: Product;
  clear: () => Promise<void>;
  clearByKeys: (keys: string[]) => Promise<void>;
  close: () => void;
}) {
  const [mode, setMode] = useState<"all" | "list">("all");
  const [rawText, setRawText] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const submitting = useRef(false);

  const fields = product.format
    .split("|")
    .map((item) => item.trim().toLowerCase());
  const hasUsername = fields.includes("username");
  const hasEmail = fields.includes("email");
  const keyLabel =
    hasUsername && hasEmail
      ? "Username hoặc Email"
      : hasUsername
        ? "Username"
        : "Email";
  const keyPlaceholder =
    hasUsername && hasEmail
      ? "username1\nusername2\nemail1@example.com"
      : hasUsername
        ? "username1\nusername2\nusername3"
        : "email1@example.com\nemail2@example.com\nemail3@example.com";

  const maxLines = 5000;
  const parsedKeys = rawText
    ? rawText
        .split(/\r?\n/)
        .map((line) => line.trim())
        .filter(Boolean)
    : [];
  const tooManyLines = mode === "list" && parsedKeys.length > maxLines;
  const readyToSubmit =
    mode === "all" || (parsedKeys.length > 0 && !tooManyLines);

  async function submit(event: FormEvent) {
    event.preventDefault();
    if (submitting.current) return;
    if (mode === "list") {
      if (!parsedKeys.length) {
        setError(`Vui lòng nhập ít nhất 1 ${keyLabel.toLowerCase()} cần xóa.`);
        return;
      }
      if (tooManyLines) {
        setError(`Tối đa ${formatNumber(maxLines)} dòng mỗi lần xóa.`);
        return;
      }
    }
    submitting.current = true;
    setBusy(true);
    setError("");
    try {
      if (mode === "all") await clear();
      else await clearByKeys(parsedKeys);
    } catch (error) {
      setError(getErrorMessage(error));
      setBusy(false);
      submitting.current = false;
    }
  }
  return (
    <Modal title="Xóa kho chưa bán" kicker="Kho hàng" close={close} busy={busy}>
      <form onSubmit={submit}>
        <fieldset disabled={busy} className="border-0 p-0 m-0">
          <p className="export-summary-line">
            Sản phẩm <strong>{product.name}</strong> hiện có{" "}
            <strong>{formatNumber(product.stock)}</strong> tài khoản chưa bán.
            Tài khoản đã bán và lịch sử đơn hàng được giữ lại.
          </p>
          <div
            className="tabs import-mode-tabs"
            role="group"
            aria-label="Chế độ xóa kho"
          >
            <button
              type="button"
              className={mode === "all" ? "selected" : ""}
              aria-pressed={mode === "all"}
              onClick={() => {
                setMode("all");
                setError("");
              }}
            >
              Xóa hết ({formatNumber(product.stock)})
            </button>
            <button
              type="button"
              className={mode === "list" ? "selected" : ""}
              aria-pressed={mode === "list"}
              onClick={() => {
                setMode("list");
                setError("");
              }}
            >
              Xóa theo danh sách
            </button>
          </div>
          {mode === "list" && (
            <div className="form-field import-paste-field">
              <label htmlFor="delete-keys">
                Dán danh sách {keyLabel} cần xóa (mỗi dòng một mục)
              </label>
              <textarea
                id="delete-keys"
                className="import-paste-area"
                rows={7}
                spellCheck={false}
                placeholder={keyPlaceholder}
                value={rawText}
                onChange={(event) => {
                  setRawText(event.target.value);
                  setError("");
                }}
              />
              {parsedKeys.length > 0 && !tooManyLines && (
                <div className="file-info flex items-center gap-2">
                  <Check size={15} />
                  {formatNumber(parsedKeys.length)} dòng sẽ được quét và xóa nếu
                  tồn tại trong kho chưa bán
                </div>
              )}
              {tooManyLines && (
                <p className="error-text" role="alert">
                  Tối đa {formatNumber(maxLines)} dòng mỗi lần xóa (hiện có{" "}
                  {formatNumber(parsedKeys.length)} dòng).
                </p>
              )}
            </div>
          )}
          {error && (
            <p className="error-text" role="alert">
              {error}
            </p>
          )}
          <div className="modal-footer export-modal-footer">
            <button
              type="button"
              className="button secondary"
              disabled={busy}
              onClick={close}
              autoFocus
            >
              Hủy
            </button>
            <button
              className="button danger"
              disabled={busy || !readyToSubmit}
            >
              {busy ? (
                <LoaderCircle size={16} className="animate-spin" />
              ) : (
                <PackageMinus size={16} />
              )}
              {mode === "all" ? "Xác nhận xóa kho" : "Xóa theo danh sách"}
            </button>
          </div>
        </fieldset>
      </form>
    </Modal>
  );
}

export function ExportStockForm({
  product,
  exportStock,
  close,
}: {
  product: Product;
  exportStock: (quantity: number | null, remove: boolean) => Promise<void>;
  close: () => void;
}) {
  const [mode, setMode] = useState<"all" | "custom">("all");
  const [quantity, setQuantity] = useState("10");
  const [remove, setRemove] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const submitting = useRef(false);

  const parsedQuantity = Number(quantity);
  const validQuantity =
    mode === "all" ||
    (Number.isInteger(parsedQuantity) &&
      parsedQuantity >= 1 &&
      parsedQuantity <= product.stock);

  async function submit(event: FormEvent) {
    event.preventDefault();
    if (submitting.current) return;
    if (mode === "custom" && !validQuantity) {
      setError(`Số lượng phải từ 1 đến ${formatNumber(product.stock)}.`);
      return;
    }
    submitting.current = true;
    setBusy(true);
    setError("");
    try {
      await exportStock(mode === "all" ? null : parsedQuantity, remove);
    } catch (failure) {
      setError(getErrorMessage(failure));
      setBusy(false);
      submitting.current = false;
    }
  }

  return (
    <Modal title="Tải kho chưa bán" kicker="Kho hàng" close={close} busy={busy}>
      <form onSubmit={submit}>
        <fieldset disabled={busy} className="border-0 p-0 m-0">
          <p className="export-summary-line">
            Sản phẩm <strong>{product.name}</strong> hiện có{" "}
            <strong>{formatNumber(product.stock)}</strong> tài khoản chưa bán.
          </p>
          <div
            className="tabs import-mode-tabs"
            role="group"
            aria-label="Chế độ tải kho"
          >
            <button
              type="button"
              className={mode === "all" ? "selected" : ""}
              aria-pressed={mode === "all"}
              onClick={() => {
                setMode("all");
                setError("");
              }}
            >
              Tải hết ({formatNumber(product.stock)})
            </button>
            <button
              type="button"
              className={mode === "custom" ? "selected" : ""}
              aria-pressed={mode === "custom"}
              onClick={() => {
                setMode("custom");
                setError("");
              }}
            >
              Theo số lượng
            </button>
          </div>
          {mode === "custom" && (
            <div className="form-field">
              <label htmlFor="export-quantity">
                Số lượng muốn tải (1–{formatNumber(product.stock)})
              </label>
              <input
                id="export-quantity"
                type="number"
                min={1}
                max={product.stock}
                step={1}
                value={quantity}
                onChange={(event) => {
                  setQuantity(event.target.value);
                  setError("");
                }}
                required
              />
            </div>
          )}
          <div className={`export-option-card ${remove ? "danger" : ""}`}>
            <label className="export-option-label" htmlFor="export-remove">
              <input
                id="export-remove"
                type="checkbox"
                checked={remove}
                onChange={(event) => setRemove(event.target.checked)}
              />
              <span className="export-option-text">
                <strong>Xóa khỏi kho sau khi tải về</strong>
                {remove && (
                  <small>
                    Các tài khoản vừa xuất sẽ bị xóa vĩnh viễn khỏi kho chưa bán
                    trên DB.
                  </small>
                )}
              </span>
            </label>
          </div>
          {error && (
            <p className="error-text" role="alert">
              {error}
            </p>
          )}
          <div className="modal-footer export-modal-footer">
            <button
              type="button"
              className="button secondary"
              onClick={close}
              disabled={busy}
            >
              Hủy
            </button>
            <button
              className={`button ${remove ? "danger" : "primary"}`}
              disabled={busy || !validQuantity}
            >
              {busy ? (
                <LoaderCircle size={16} className="animate-spin" />
              ) : (
                <Download size={16} />
              )}
              {remove ? "Tải về & xóa khỏi kho" : "Tải về TXT"}
            </button>
          </div>
        </fieldset>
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
    // product_type is fixed by the server when a product is created and cannot be edited.
    const body = {
      name: String(form.get("name")).trim(),
      price: Number(form.get("price")),
      format: String(form.get("format")),
    };
    try {
      await save(
        product
          ? body
          : {
              ...body,
              description: String(form.get("description")),
            },
        product?.id,
      );
    } catch (error) {
      setError(getErrorMessage(error));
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
          </div>
          <div className="form-field">
            <label htmlFor="product-format">Định dạng TXT</label>
            <textarea
              id="product-format"
              name="format"
              value={format}
              onChange={(event) => {
                setFormat(event.target.value);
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
  maxFileMb,
  save,
  close,
}: {
  products: Product[];
  selected?: Product;
  maxFileMb: number;
  save: (
    source: File | string,
    product: Product,
    notify: boolean,
  ) => Promise<void>;
  close: () => void;
}) {
  const [id, setId] = useState(selected?.id ?? products[0]?.id),
    [mode, setMode] = useState<"file" | "paste">("file"),
    [file, setFile] = useState<File>(),
    [pastedText, setPastedText] = useState(""),
    [error, setError] = useState(""),
    [busy, setBusy] = useState(false),
    [dragging, setDragging] = useState(false);
  const [notify, setNotify] = useState(false);
  const product = products.find((product) => product.id === id);
  const maxFileBytes = maxFileMb * 1024 * 1024;
  const maxPasteLines = 500;
  const sizeError = `Nội dung nhập kho tối đa ${maxFileMb} MB.`;
  const pasteLimitError = `Chế độ dán nội dung tối đa ${maxPasteLines} dòng. Với số lượng lớn hơn, vui lòng tải lên bằng file TXT.`;
  const pastedLines = pastedText
    ? pastedText.split(/\r?\n/).filter((line) => line.trim().length > 0).length
    : 0;
  const pastedBytes = pastedText
    ? new TextEncoder().encode(pastedText).length
    : 0;
  const pasteTooManyLines = mode === "paste" && pastedLines > maxPasteLines;
  const readyToSubmit =
    !!product &&
    (mode === "file"
      ? !!file
      : pastedLines > 0 && pastedLines <= maxPasteLines);
  function choose(file?: File) {
    setError("");
    setFile(undefined);
    if (!file) return;
    if (!file.name.toLowerCase().endsWith(".txt"))
      return setError("Vui lòng chọn file .txt.");
    if (file.size > maxFileBytes) return setError(sizeError);
    setFile(file);
  }
  async function submit(event: FormEvent) {
    event.preventDefault();
    if (!product) return setError("Vui lòng chọn sản phẩm.");
    let payload: File | string;
    if (mode === "file") {
      if (!file) return setError("Vui lòng chọn sản phẩm và file TXT.");
      if (file.size > maxFileBytes) return setError(sizeError);
      payload = file;
    } else {
      if (!pastedLines)
        return setError("Vui lòng dán ít nhất 1 dòng tài khoản.");
      if (pastedLines > maxPasteLines) return setError(pasteLimitError);
      if (pastedBytes > maxFileBytes) return setError(sizeError);
      payload = pastedText;
    }
    setBusy(true);
    setError("");
    try {
      await save(payload, product, notify);
    } catch (error) {
      setError(getErrorMessage(error));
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
          <StyledSelect
            id="import-product"
            label="Chọn sản phẩm"
            icon={Package}
            className="import-product-select"
            value={id ?? ""}
            disabled={busy || !products.length}
            options={products.map((product) => ({
              value: product.id,
              label: `#${product.id} · ${product.name}`,
            }))}
            change={(value) => {
              if (typeof value === "number") setId(value);
            }}
          />
          {product && (
            <div className="format-box">
              <span>Định dạng đang áp dụng</span>
              <code>{product.format}</code>
            </div>
          )}
          <div
            className="tabs import-mode-tabs"
            role="group"
            aria-label="Cách nhập tài nguyên"
          >
            <button
              type="button"
              className={mode === "file" ? "selected" : ""}
              aria-pressed={mode === "file"}
              onClick={() => {
                setMode("file");
                setError("");
              }}
            >
              Chọn file TXT
            </button>
            <button
              type="button"
              className={mode === "paste" ? "selected" : ""}
              aria-pressed={mode === "paste"}
              onClick={() => {
                setMode("paste");
                setError("");
              }}
            >
              Dán nội dung
            </button>
          </div>
          {mode === "file" ? (
            <>
              <div
                className={`drop-zone ${dragging ? "dragging" : ""}`}
                onDragOver={(event) => {
                  event.preventDefault();
                  if (!busy) setDragging(true);
                }}
                onDragLeave={() => setDragging(false)}
                onDrop={(event) => {
                  event.preventDefault();
                  setDragging(false);
                  if (!busy) choose(event.dataTransfer.files[0]);
                }}
              >
                <FileUp className="mx-auto" />
                <strong>Kéo thả file TXT vào đây</strong>
                <small>
                  hoặc nhấn để chọn file · UTF-8 · Tối đa {maxFileMb} MB
                </small>
                <input
                  aria-label="Chọn file TXT"
                  type="file"
                  accept=".txt,text/plain"
                  onChange={(event) => choose(event.target.files?.[0])}
                />
              </div>
              {file && (
                <div className="file-info flex items-center gap-2">
                  <Check size={15} />
                  {file.name} · {(file.size / 1024).toFixed(1)} KB
                </div>
              )}
            </>
          ) : (
            <div className="form-field import-paste-field">
              <label htmlFor="import-paste">
                Dán danh sách tài khoản (tối đa {maxPasteLines} dòng)
              </label>
              <textarea
                id="import-paste"
                className="import-paste-area"
                rows={8}
                spellCheck={false}
                placeholder={
                  product
                    ? `${product.format}\n${product.format}\n${product.format}`
                    : "line1\nline2\nline3"
                }
                value={pastedText}
                onChange={(event) => {
                  setPastedText(event.target.value);
                  setError("");
                }}
              />
              {pastedLines > 0 && !pasteTooManyLines && (
                <div className="file-info flex items-center gap-2">
                  <Check size={15} />
                  {formatNumber(pastedLines)} / {maxPasteLines} dòng ·{" "}
                  {(pastedBytes / 1024).toFixed(1)} KB
                </div>
              )}
              {pasteTooManyLines && (
                <p className="error-text" role="alert">
                  {pasteLimitError} (Hiện có {formatNumber(pastedLines)} dòng)
                </p>
              )}
            </div>
          )}
          <div className="export-option-card import-notify-card">
            <label className="export-option-label" htmlFor="import-notify">
              <input
                id="import-notify"
                type="checkbox"
                checked={notify}
                onChange={(event) => setNotify(event.target.checked)}
              />
              <span className="export-option-text">
                <strong>Gửi thông báo nhập hàng</strong>
              </span>
            </label>
          </div>
          {error && (
            <p className="error-text" role="alert">
              {error}
            </p>
          )}
          <div className="modal-footer export-modal-footer">
            <button type="button" className="button secondary" onClick={close}>
              Hủy
            </button>
            <button className="button primary" disabled={!readyToSubmit}>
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
