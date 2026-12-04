import { useEffect, useRef, useState } from "react";
import { formatMoney } from "../../lib/formatters";
import RevenuePeriodSelect from "./RevenuePeriodSelect";
import type { Overview, RevenuePeriod, RevenueSeries } from "../../lib/types";

const periods: Record<RevenuePeriod, { label: string; unit: string }> = {
  "12months": { label: "12 Tháng", unit: "tháng" },
  "7days": { label: "7 Ngày", unit: "ngày" },
  "24hours": { label: "24 Giờ", unit: "giờ" },
};

function dailyFallback(daily: Overview["daily"]): RevenueSeries {
  const parts = new Intl.DateTimeFormat("en-CA", {
    timeZone: "Asia/Bangkok",
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
  }).formatToParts(new Date());
  const part = (type: string) =>
    parts.find((item) => item.type === type)!.value;
  const today = new Date(
    `${part("year")}-${part("month")}-${part("day")}T00:00:00+07:00`,
  );
  return {
    period: "7days",
    points: Array.from({ length: 7 }, (_, index) => {
      const date = new Date(today.getTime() - (6 - index) * 86400000);
      const key = new Intl.DateTimeFormat("en-CA", {
        timeZone: "Asia/Bangkok",
        year: "numeric",
        month: "2-digit",
        day: "2-digit",
      }).format(date);
      const row = daily.find((day) => day.day === key);
      return {
        key,
        label: new Intl.DateTimeFormat("vi-VN", {
          timeZone: "Asia/Bangkok",
          day: "numeric",
          month: "numeric",
        }).format(date),
        revenue: row?.revenue ?? 0,
        orders: row?.orders ?? 0,
      };
    }),
  };
}

export default function RevenueChart({
  daily,
  chart,
  period,
  changePeriod,
}: {
  daily: Overview["daily"];
  chart?: RevenueSeries;
  period: RevenuePeriod;
  changePeriod: (period: RevenuePeriod) => void;
}) {
  const [selected, setSelected] = useState<string>();
  const scroll = useRef<HTMLDivElement>(null);
  const series = chart ?? dailyFallback(daily);
  const { points } = series;
  const current = points.find((point) => point.key === selected);
  const display = periods[series.period];
  const max = Math.max(1, ...points.map((point) => point.revenue));
  const total = points.reduce((sum, point) => sum + point.revenue, 0);
  const ticks = [max, max / 2, 0];
  useEffect(() => {
    setSelected(undefined);
    if (scroll.current) scroll.current.scrollLeft = scroll.current.scrollWidth;
  }, [series.period]);
  const compact = (value: number) =>
    new Intl.NumberFormat("vi-VN", {
      notation: "compact",
      maximumFractionDigits: 1,
    }).format(value);
  return (
    <section className="panel revenue-panel" data-period={series.period}>
      <div className="panel-header">
        <div>
          <h2>Doanh thu cửa hàng</h2>
          <p>
            Hoạt động bán hàng trong {display.label.toLocaleLowerCase("vi-VN")}{" "}
            gần nhất.
          </p>
        </div>
        <RevenuePeriodSelect
          value={period}
          options={(Object.keys(periods) as RevenuePeriod[]).map((value) => ({
            value,
            label: periods[value].label,
          }))}
          change={(value) => {
            setSelected(undefined);
            changePeriod(value);
          }}
        />
      </div>
      <div
        className="chart-area chart-with-axis"
        aria-busy={period !== series.period}
      >
        <div className="chart-total">
          {formatMoney(current?.revenue ?? total)}
        </div>
        <div className="chart-body">
          <div className="chart-axis" aria-hidden="true">
            {ticks.map((tick, index) => (
              <span key={index}>{compact(tick)}</span>
            ))}
          </div>
          <div className="chart-scroll" ref={scroll}>
            <div
              className="revenue-bars"
              role="group"
              aria-label={`Doanh thu theo ${display.unit}`}
            >
              {points.map((point, index) => (
                <button
                  key={point.key}
                  className={`revenue-column ${selected === point.key ? "selected" : ""}`}
                  onMouseEnter={() => setSelected(point.key)}
                  onMouseLeave={() => setSelected(undefined)}
                  onFocus={() => setSelected(point.key)}
                  onBlur={() => setSelected(undefined)}
                  aria-label={`${point.label}: ${formatMoney(point.revenue)}`}
                  title={`${point.key}: ${formatMoney(point.revenue)}`}
                >
                  <span className="bar-space">
                    <span
                      className="bar"
                      style={{
                        height: `${Math.max(point.revenue ? 4 : 1, (point.revenue / max) * 100)}%`,
                      }}
                    />
                  </span>
                  <span
                    className="bar-label"
                    style={{
                      visibility:
                        series.period === "24hours" &&
                        index % 3 !== 0 &&
                        index !== points.length - 1
                          ? "hidden"
                          : undefined,
                    }}
                  >
                    {point.label}
                  </span>
                </button>
              ))}
            </div>
          </div>
        </div>
        <div className="chart-caption flex items-center gap-1.5">
          <span className="dot" />
          {total
            ? "Doanh thu từ các đơn đã tạo · Giờ Việt Nam"
            : `Chưa có doanh thu trong ${display.label.toLocaleLowerCase("vi-VN")} gần nhất`}
        </div>
      </div>
    </section>
  );
}
