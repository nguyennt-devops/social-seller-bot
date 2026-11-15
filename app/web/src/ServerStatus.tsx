import { useEffect, useState } from "react";
import { formatTitleCase } from "./formatting";
import "./server-status.css";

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
    let pending: AbortController | undefined;

    async function ping() {
      window.clearTimeout(timer);
      pending?.abort();
      const controller = new AbortController();
      pending = controller;
      try {
        const response = await fetch("/health", {
          cache: "no-store",
          signal: AbortSignal.any([
            controller.signal,
            AbortSignal.timeout(4000),
          ]),
        });
        const body = await response.json();
        if (!disposed && pending === controller) {
          setStatus(
            response.ok && body?.status === "ok" ? "online" : "offline",
          );
        }
      } catch {
        if (!disposed && pending === controller) setStatus("offline");
      } finally {
        if (!disposed && pending === controller) {
          pending = undefined;
          timer = window.setTimeout(ping, 10000);
        }
      }
    }

    function offline() {
      window.clearTimeout(timer);
      pending?.abort();
      pending = undefined;
      setStatus("offline");
      timer = window.setTimeout(ping, 10000);
    }
    function visible() {
      if (document.visibilityState === "visible") void ping();
    }
    void ping();
    window.addEventListener("online", ping);
    window.addEventListener("offline", offline);
    document.addEventListener("visibilitychange", visible);
    return () => {
      disposed = true;
      window.clearTimeout(timer);
      pending?.abort();
      window.removeEventListener("online", ping);
      window.removeEventListener("offline", offline);
      document.removeEventListener("visibilitychange", visible);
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
