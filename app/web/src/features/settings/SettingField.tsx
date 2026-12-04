import type { ReactNode } from "react";
export function Setting({ label, value }: { label: string; value: ReactNode }) {
  return (
    <div className="settings-row">
      <span>{label}</span>
      <strong>{value}</strong>
    </div>
  );
}
