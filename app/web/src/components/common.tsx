import type { ReactNode } from "react";
import { Package, Plus } from "lucide-react";

export function Skeleton({ lines = 3 }: { lines?: number }) {
  return (
    <div className="skeleton" aria-hidden="true">
      {Array.from({ length: lines }, (_, index) => (
        <span key={index} className="skeleton-line" />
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
