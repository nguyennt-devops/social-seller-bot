import { useEffect, useRef, useState } from "react";
import type { FormEvent } from "react";
import {
  Check,
  ImagePlus,
  LoaderCircle,
  Megaphone,
  Send,
  Users,
  X,
} from "lucide-react";
import { formatNumber, formatTimestamp, getErrorMessage } from "../formatting";
import type { Announcement } from "../types";
import "./announcements.css";

type AnnouncementHistory = { items: Announcement[]; audience: number };
const imageTypes = ["image/jpeg", "image/png", "image/webp"];

function readImage(file: File): Promise<string> {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(String(reader.result));
    reader.onerror = () =>
      reject(new Error("Không đọc được ảnh. Vui lòng chọn lại."));
    reader.readAsDataURL(file);
  });
}

export default function Announcements({
  api,
  demoMode,
  refreshVersion,
}: {
  api: <ResponseBody>(
    path: string,
    options?: RequestInit,
  ) => Promise<ResponseBody>;
  demoMode: boolean;
  refreshVersion: number;
}) {
  const [history, setHistory] = useState<AnnouncementHistory>();
  const [text, setText] = useState("");
  const [image, setImage] = useState<File>();
  const [imagePreview, setImagePreview] = useState("");
  const [sending, setSending] = useState(false);
  const [error, setError] = useState("");
  const [loadError, setLoadError] = useState("");
  const [success, setSuccess] = useState("");
  const [version, setVersion] = useState(0);
  const requestId = useRef(crypto.randomUUID());
  const imageInput = useRef<HTMLInputElement>(null);

  useEffect(() => {
    if (!image) {
      setImagePreview("");
      return;
    }
    const imageUrl = URL.createObjectURL(image);
    setImagePreview(imageUrl);
    return () => URL.revokeObjectURL(imageUrl);
  }, [image]);

  useEffect(() => {
    const controller = new AbortController();
    let timer: number | undefined;
    let pending = false;
    async function load() {
      if (pending || controller.signal.aborted) return;
      pending = true;
      window.clearTimeout(timer);
      try {
        const result = await api<AnnouncementHistory>("/announcements", {
          signal: controller.signal,
        });
        if (!controller.signal.aborted) {
          setHistory(result);
          setLoadError("");
        }
      } catch (failure) {
        if (!controller.signal.aborted) setLoadError(getErrorMessage(failure));
      } finally {
        pending = false;
        if (!controller.signal.aborted)
          timer = window.setTimeout(() => void load(), 5000);
      }
    }
    void load();
    return () => {
      controller.abort();
      window.clearTimeout(timer);
    };
  }, [api, version, refreshVersion]);

  function changeDraft() {
    requestId.current = crypto.randomUUID();
    setError("");
    setSuccess("");
  }

  function chooseImage(file?: File) {
    if (!file) return;
    if (!imageTypes.includes(file.type) || file.size > 8 * 1024 * 1024) {
      setError("Chọn ảnh JPG, PNG hoặc WebP, tối đa 8 MB.");
      if (imageInput.current) imageInput.current.value = "";
      return;
    }
    changeDraft();
    setImage(file);
  }

  async function send(event: FormEvent) {
    event.preventDefault();
    if (sending || demoMode || !history?.audience || (!text.trim() && !image))
      return;
    setSending(true);
    setError("");
    setSuccess("");
    try {
      const created = await api<Announcement>("/announcements", {
        method: "POST",
        body: JSON.stringify({
          request_id: requestId.current,
          text: text.trim(),
          image_data_url: image ? await readImage(image) : null,
        }),
      });
      setHistory(
        (current) =>
          current && {
            ...current,
            items: [
              created,
              ...current.items.filter((item) => item.id !== created.id),
            ].slice(0, 20),
          },
      );
      setSuccess(
        `Đã xếp lịch gửi thông báo đến ${formatNumber(created.total)} khách hàng.`,
      );
      setText("");
      setImage(undefined);
      requestId.current = crypto.randomUUID();
      if (imageInput.current) imageInput.current.value = "";
      setVersion((current) => current + 1);
    } catch (failure) {
      setError(getErrorMessage(failure));
    } finally {
      setSending(false);
    }
  }

  return (
    <div className="announcements-page">
      <div className="announcement-audience panel">
        <span className="announcement-audience-icon">
          <Users size={21} />
        </span>
        <div>
          <strong>
            {history ? formatNumber(history.audience) : "…"} khách hàng nhận
            thông báo
          </strong>
          <p>
            Gửi đến toàn bộ khách đã tương tác với bot, không bao gồm quản trị viên.
          </p>
        </div>
        <span className="small-chip">Telegram</span>
      </div>
      {demoMode && (
        <p className="notice">
          Chế độ demo chỉ xem trước, không gửi thông báo thật.
        </p>
      )}
      {loadError && (
        <p role="alert" className="notice amber">
          {loadError}{" "}
          <button
            className="button secondary"
            onClick={() => setVersion((current) => current + 1)}
          >
            Thử lại
          </button>
        </p>
      )}
      <div className="announcement-layout">
        <section className="panel announcement-compose">
          <div className="panel-header">
            <div>
              <h2>Soạn thông báo</h2>
              <p>Chia sẻ cập nhật, ưu đãi hoặc thông tin mới với khách hàng.</p>
            </div>
            <Megaphone size={19} />
          </div>
          <form onSubmit={send}>
            <fieldset disabled={sending}>
              <div className="form-field">
                <label htmlFor="announcement-content">Nội dung</label>
                <textarea
                  id="announcement-content"
                  rows={10}
                  maxLength={12000}
                  value={text}
                  placeholder="Nhập nội dung bạn muốn gửi đến khách hàng…"
                  onChange={(event) => {
                    changeDraft();
                    setText(event.target.value);
                  }}
                />
                <div className="announcement-input-footer">
                  <span>Giữ nguyên xuống dòng trong tin nhắn.</span>
                  <span>{formatNumber(text.length)} / 12.000</span>
                </div>
              </div>
              <div className="form-field announcement-image-field">
                <label htmlFor="announcement-image">
                  Ảnh đính kèm{" "}
                  <span className="text-muted">(không bắt buộc)</span>
                </label>
                <input
                  ref={imageInput}
                  id="announcement-image"
                  type="file"
                  accept="image/jpeg,image/png,image/webp"
                  onChange={(event) => chooseImage(event.target.files?.[0])}
                />
                {image ? (
                  <div className="announcement-image-picked">
                    <ImagePlus size={18} />
                    <span>{image.name}</span>
                    <button
                      type="button"
                      className="icon-button"
                      aria-label="Xóa ảnh đính kèm"
                      onClick={() => {
                        changeDraft();
                        setImage(undefined);
                        if (imageInput.current) imageInput.current.value = "";
                      }}
                    >
                      <X size={16} />
                    </button>
                  </div>
                ) : (
                  <label
                    className="announcement-image-upload"
                    htmlFor="announcement-image"
                  >
                    <ImagePlus size={24} />
                    <strong>Chọn ảnh từ thiết bị</strong>
                    <span>JPG, PNG hoặc WebP · tối đa 8 MB</span>
                  </label>
                )}
              </div>
              <p className="announcement-help">
                Bạn có thể gửi riêng chữ, riêng ảnh hoặc cả hai. Nội dung dài sẽ
                được chia thành các tin liên tiếp.
              </p>
              {error && (
                <p role="alert" className="error-text">
                  {error}
                </p>
              )}
              {success && (
                <p role="status" className="announcement-success">
                  <Check size={17} />
                  {success}
                </p>
              )}
              <div className="announcement-send-row">
                <span>
                  {history?.audience === 0
                    ? "Chưa có khách hàng để gửi."
                    : "Thông báo sẽ được gửi dần đến từng khách hàng."}
                </span>
                <button
                  className="button primary"
                  disabled={
                    sending ||
                    demoMode ||
                    !history?.audience ||
                    (!text.trim() && !image)
                  }
                >
                  {sending ? (
                    <LoaderCircle size={16} className="animate-spin" />
                  ) : (
                    <Send size={16} />
                  )}
                  {sending ? "Đang xếp lịch…" : "Gửi thông báo"}
                </button>
              </div>
            </fieldset>
          </form>
        </section>
        <aside className="announcement-preview">
          <div className="announcement-preview-heading">
            <strong>Xem trước tin nhắn</strong>
            <span>Telegram</span>
          </div>
          <div className="announcement-chat">
            <div className="announcement-bubble">
              {imagePreview && (
                <img src={imagePreview} alt="Ảnh xem trước thông báo" />
              )}
              <div
                className={`announcement-preview-text ${!text.trim() ? "placeholder" : ""}`}
              >
                {text.trim() ||
                  (image
                    ? "Ảnh đính kèm sẽ được gửi đến khách hàng."
                    : "Nội dung thông báo của bạn sẽ hiển thị tại đây.")}
              </div>
              <span className="announcement-preview-time">
                {new Date().toLocaleTimeString("vi-VN", {
                  hour: "2-digit",
                  minute: "2-digit",
                  timeZone: "Asia/Bangkok",
                })}{" "}
                ✓✓
              </span>
            </div>
          </div>
          <p>
            Ảnh xuất hiện trước nội dung. Giao diện thực tế có thể khác theo
            thiết bị và độ dài tin.
          </p>
        </aside>
      </div>
      <section className="panel announcement-history">
        <div className="panel-header">
          <div>
            <h2>Lịch sử thông báo</h2>
            <p>Theo dõi 20 lượt gửi gần nhất. Kết quả tự cập nhật.</p>
          </div>
        </div>
        {!history ? (
          <p className="announcement-history-empty" role="status">
            Đang tải lịch sử…
          </p>
        ) : !history.items.length ? (
          <div className="announcement-history-empty">
            <Megaphone size={24} />
            <strong>Chưa có thông báo nào</strong>
            <span>Thông báo đã gửi sẽ xuất hiện tại đây.</span>
          </div>
        ) : (
          <div className="announcement-history-list">
            {history.items.map((item) => (
              <article key={item.id} className="announcement-history-item">
                <div className="announcement-history-content">
                  <span className="announcement-history-kind">
                    {item.has_image ? "Ảnh và thông báo" : "Thông báo văn bản"}{" "}
                    · #{item.id}
                  </span>
                  <p>{item.text || "Thông báo chỉ có ảnh"}</p>
                  <time>{formatTimestamp(item.created_at)}</time>
                </div>
                <div className="announcement-delivery">
                  <span className={`pill ${item.pending ? "muted" : ""}`}>
                    {item.pending ? "Đang gửi" : "Hoàn tất"}
                  </span>
                  <strong>
                    {formatNumber(item.sent)} / {formatNumber(item.total)} đã
                    gửi
                  </strong>
                  <span>
                    {formatNumber(item.pending)} đang chờ ·{" "}
                    {formatNumber(item.skipped)} không gửi được
                  </span>
                  <progress
                    aria-label={`Tiến độ thông báo ${item.id}`}
                    max={Math.max(1, item.total)}
                    value={item.sent + item.skipped}
                  />
                </div>
              </article>
            ))}
          </div>
        )}
      </section>
    </div>
  );
}
