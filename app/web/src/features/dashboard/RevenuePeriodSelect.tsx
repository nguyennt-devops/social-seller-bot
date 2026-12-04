import { CalendarDays } from "lucide-react";
import StyledSelect from "../../components/StyledSelect";
import type { RevenuePeriod } from "../../lib/types";

export default function RevenuePeriodSelect({
  value,
  options,
  change,
}: {
  value: RevenuePeriod;
  options: { value: RevenuePeriod; label: string }[];
  change: (value: RevenuePeriod) => void;
}) {
  return (
    <StyledSelect
      value={value}
      options={options}
      change={change}
      label="Khoảng thời gian doanh thu"
      icon={CalendarDays}
    />
  );
}
