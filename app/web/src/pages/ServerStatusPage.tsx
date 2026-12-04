import { useEffect, useState } from "react";
import { formatTitleCase } from "../lib/formatters";
import "../styles/server-status.css";

type Status = "checking" | "online" | "offline";
const labels: Record<Status, string> = {
  checking: "Đang kiểm tra server",
  online: "Server đang hoạt động",
  offline: "Mất kết nối server",
};
const shortLabels: Record<Status, string> = {
  checking: "Đang kiểm tra",
  online: "Đang hoạt động",
  offline: "Mất kết nối",
};

export default function ServerStatus() {
  const [status, setStatus] = useState<Status>("checking");

  useEffect(() => {
    let disposed = false;
    let timer: number | undefined;
    let active: symbol | undefined;

    async function ping() {
      if (disposed || active || document.hidden) return;
      window.clearTimeout(timer);
      const token = Symbol();
      active = token;
      try {
        const response = await fetch("/health", {
          cache: "no-store",
          signal: AbortSignal.timeout(4000),
        });
        const body = await response.json();
        if (!disposed && active === token) {
          setStatus(
            response.ok && body?.status === "ok" ? "online" : "offline",
          );
        }
      } catch {
        if (!disposed && active === token) setStatus("offline");
      } finally {
        if (!disposed && active === token) {
          active = undefined;
          if (!document.hidden) timer = window.setTimeout(ping, 10000);
        }
      }
    }

    function offline() {
      window.clearTimeout(timer);
      active = undefined;
      setStatus("offline");
      if (!document.hidden) timer = window.setTimeout(ping, 10000);
    }
    function visibilityChanged() {
      if (document.hidden) {
        window.clearTimeout(timer);
      } else {
        void ping();
      }
    }
    void ping();
    window.addEventListener("online", ping);
    window.addEventListener("offline", offline);
    document.addEventListener("visibilitychange", visibilityChanged);
    return () => {
      disposed = true;
      window.clearTimeout(timer);
      active = undefined;
      window.removeEventListener("online", ping);
      window.removeEventListener("offline", offline);
      document.removeEventListener("visibilitychange", visibilityChanged);
    };
  }, []);

  return (
    <span
      className={`connection server-status ${status}`}
      role="status"
      aria-label={labels[status]}
      title={formatTitleCase(labels[status])}
    >
      <i aria-hidden="true" />
      <span className="server-status-text">{shortLabels[status]}</span>
    </span>
  );
}
