import type { ReactNode } from "react";
import { ChevronRight, CircleHelp } from "lucide-react";
import type { LucideIcon } from "lucide-react";

export function StatisticCard({
  label,
  value,
  note,
  icon: Icon,
}: {
  label: string;
  value: string;
  note: string;
  icon: LucideIcon;
}) {
  return (
    <div className="stat-card">
      <div className="stat-top">
        <span>{label}</span>
        <span className="stat-icon">
          <Icon size={17} />
        </span>
      </div>
      <div className="stat-value">{value}</div>
      <div className="stat-foot">{note}</div>
    </div>
  );
}
export function QuickAction({
  icon: Icon,
  title,
  description,
  click,
}: {
  icon: LucideIcon;
  title: string;
  description: string;
  click: () => void;
}) {
  return (
    <button className="quick-item" onClick={click}>
      <span className="quick-icon">
        <Icon size={17} />
      </span>
      <div>
        <strong>{title}</strong>
        <small>{description}</small>
      </div>
      <span>
        <ChevronRight size={14} />
      </span>
    </button>
  );
}
export function InformationNotice({
  children,
  amber,
}: {
  children: ReactNode;
  amber?: boolean;
}) {
  return (
    <div className={`notice ${amber ? "amber" : ""}`}>
      <CircleHelp size={18} className="shrink-0 mt-0.5" />
      <div>{children}</div>
    </div>
  );
}
