import type { ReactNode } from "react";
import { Package, Plus, Rows3 } from "lucide-react";
import StyledSelect from "./StyledSelect";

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
  more,
  busy,
  total,
  pageSize,
  changePageSize,
  change,
}: {
  offset: number;
  more: boolean;
  busy: boolean;
  total?: number;
  pageSize: number;
  changePageSize: (pageSize: number) => void;
  change: (offset: number) => void;
}) {
  const page = Math.floor(offset / pageSize) + 1;
  const pages =
    total !== undefined ? Math.max(1, Math.ceil(total / pageSize)) : undefined;
  return (
    <div className="pager">
      <div className="pager-summary">
        <StyledSelect
          label="Số kết quả mỗi trang"
          icon={Rows3}
          className="pager-page-size"
          value={pageSize}
          disabled={busy}
          options={[20, 50, 100, 200].map((size) => ({
            value: size,
            label: String(size),
          }))}
          change={changePageSize}
        />
        <span>/ trang</span>
        {pages !== undefined && ` · Trang ${page} / ${pages}`}
      </div>
      <div>
        <button
          className="button secondary"
          disabled={!offset || busy}
          onClick={() => change(Math.max(0, offset - pageSize))}
        >
          Trước
        </button>
        <button
          className="button secondary"
          disabled={!more || busy}
          onClick={() => change(offset + pageSize)}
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
