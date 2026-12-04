import { useEffect, useRef, useState } from "react";
import type { FormEvent } from "react";
import {
  Bold,
  Check,
  ImagePlus,
  LoaderCircle,
  Megaphone,
  Send,
  Users,
  X,
} from "lucide-react";
import { formatNumber, formatTimestamp, getErrorMessage } from "../lib/formatters";
import type { Announcement } from "../lib/types";
import { boldMarks, boldRanges, readBoldClipboard, renderBold } from "../features/announcements/RichText";
import type { BoldRange } from "../features/announcements/RichText";
import "../styles/announcements.css";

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
  refreshVersion,
}: {
  api: <ResponseBody>(
    path: string,
    options?: RequestInit,
  ) => Promise<ResponseBody>;
  refreshVersion: number;
}) {
  const [history, setHistory] = useState<AnnouncementHistory>();
  const [text, setText] = useState("");
  const [ranges, setRanges] = useState<BoldRange[]>([]);
  const content = useRef<HTMLTextAreaElement>(null);
  const [image, setImage] = useState<File>();
  const [imagePreview, setImagePreview] = useState("");
  const [sending, setSending] = useState(false);
  const [error, setError] = useState("");
  const [loadError, setLoadError] = useState("");
  const [success, setSuccess] = useState("");
  const [version, setVersion] = useState(0);
  const requestId = useRef(crypto.randomUUID());
  const imageInput = useRef<HTMLInputElement>(null);
  const trimmed = text.trim();
  const leading = text.length - text.trimStart().length;
  const previewRanges = boldRanges(
    boldMarks(text.length, ranges).slice(leading, leading + trimmed.length),
  );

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
    let disposed = false;
    let timer: number | undefined;
    let pending = false;
    async function load() {
      if (pending || disposed || document.hidden) return;
      pending = true;
      window.clearTimeout(timer);
      try {
        const result = await api<AnnouncementHistory>("/announcements");
        if (!disposed) {
          setHistory(result);
          setLoadError("");
        }
      } catch (failure) {
        if (!disposed) setLoadError(getErrorMessage(failure));
      } finally {
        pending = false;
        if (!disposed && !document.hidden)
          timer = window.setTimeout(() => void load(), 5000);
      }
    }
    function visibilityChanged() {
      if (document.hidden) window.clearTimeout(timer);
      else void load();
    }
    void load();
    document.addEventListener("visibilitychange", visibilityChanged);
    return () => {
      disposed = true;
      window.clearTimeout(timer);
      document.removeEventListener("visibilitychange", visibilityChanged);
    };
  }, [api, version, refreshVersion]);

  function changeDraft() {
    requestId.current = crypto.randomUUID();
    setError("");
    setSuccess("");
  }

  function editText(next: string) {
    let start = 0;
    while (
      start < text.length &&
      start < next.length &&
      text[start] === next[start]
    )
      start++;
    let end = text.length;
    let nextEnd = next.length;
    while (
      end > start &&
      nextEnd > start &&
      text[end - 1] === next[nextEnd - 1]
    ) {
      end--;
      nextEnd--;
    }
    const marks = boldMarks(text.length, ranges);
    const inherited = marks[start - 1] && marks[end];
    const nextMarks = [
      ...marks.slice(0, start),
      ...Array<boolean>(nextEnd - start).fill(Boolean(inherited)),
      ...marks.slice(end),
    ];
    let offset = 0;
    for (const character of next) {
      if (character.length === 2) {
        nextMarks[offset] = nextMarks[offset + 1] =
          nextMarks[offset] || nextMarks[offset + 1];
      }
      offset += character.length;
    }
    setRanges(boldRanges(nextMarks));
    changeDraft();
    setText(next);
  }

  function toggleBold() {
    const editor = content.current;
    if (!editor) return;
    const { selectionStart: start, selectionEnd: end } = editor;
    editor.focus();
    if (start === end) return;
    const marks = boldMarks(text.length, ranges);
    marks.fill(!marks.slice(start, end).every(Boolean), start, end);
    changeDraft();
    setRanges(boldRanges(marks));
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
    if (sending || !history?.audience || (!text.trim() && !image))
      return;
    setSending(true);
    setError("");
    setSuccess("");
    try {
      const created = await api<Announcement>("/announcements", {
        method: "POST",
        body: JSON.stringify({
          request_id: requestId.current,
          text: trimmed,
          ...(previewRanges.length ? { bold_ranges: previewRanges } : {}),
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
      setRanges([]);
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
            {history ? formatNumber(history.audience) : "…"} Khách hàng nhận
            thông báo
          </strong>
          <p>
            Gửi đến toàn bộ khách đã tương tác với bot, không bao gồm quản trị
            viên.
          </p>
        </div>
        <span className="small-chip">Telegram</span>
      </div>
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
                <div className="announcement-formatting">
                  <button
                    type="button"
                    className="button secondary"
                    onMouseDown={(event) => event.preventDefault()}
                    onClick={toggleBold}
                  >
                    <Bold size={16} aria-hidden="true" />
                    In đậm
                  </button>
                  <span>
                    Bôi đen đoạn cần định dạng hoặc dán chữ đã in đậm.
                  </span>
                </div>
                <textarea
                  ref={content}
                  id="announcement-content"
                  rows={10}
                  maxLength={12000}
                  value={text}
                  placeholder="Nhập nội dung bạn muốn gửi đến khách hàng…"
                  onChange={(event) => editText(event.target.value)}
                  onKeyDown={(event) => {
                    if (
                      (event.ctrlKey || event.metaKey) &&
                      event.key.toLowerCase() === "b" &&
                      event.currentTarget.selectionStart !==
                        event.currentTarget.selectionEnd
                    ) {
                      event.preventDefault();
                      toggleBold();
                    }
                  }}
                  onPaste={(event) => {
                    const html = event.clipboardData.getData("text/html");
                    if (!html) return;
                    const pasted = readBoldClipboard(html);
                    if (!pasted.marks.some(Boolean)) return;
                    const editor = event.currentTarget;
                    const { selectionStart: start, selectionEnd: end } = editor;
                    const available = 12000 - (text.length - (end - start));
                    let inserted = pasted.text.slice(0, available);
                    if (/[\uD800-\uDBFF]$/.test(inserted))
                      inserted = inserted.slice(0, -1);
                    event.preventDefault();
                    const marks = boldMarks(text.length, ranges);
                    setRanges(
                      boldRanges([
                        ...marks.slice(0, start),
                        ...pasted.marks.slice(0, inserted.length),
                        ...marks.slice(end),
                      ]),
                    );
                    changeDraft();
                    setText(text.slice(0, start) + inserted + text.slice(end));
                    requestAnimationFrame(() =>
                      editor.setSelectionRange(
                        start + inserted.length,
                        start + inserted.length,
                      ),
                    );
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
                {trimmed
                  ? renderBold(trimmed, previewRanges)
                  : image
                    ? "Ảnh đính kèm sẽ được gửi đến khách hàng."
                    : "Nội dung thông báo của bạn sẽ hiển thị tại đây."}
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
                  <p>
                    {item.text
                      ? renderBold(item.text, item.bold_ranges)
                      : "Thông báo chỉ có ảnh"}
                  </p>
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
