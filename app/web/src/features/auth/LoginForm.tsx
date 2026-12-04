import { useRef, useState } from "react";
import type { FormEvent } from "react";
import { Eye, EyeOff, KeyRound, LoaderCircle, ShieldCheck } from "lucide-react";
import { getErrorMessage } from "../../lib/formatters";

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
      setError(getErrorMessage(error));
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
              onChange={(event) => {
                setKey(event.target.value);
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
              onClick={() => setVisible((currentValue) => !currentValue)}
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
