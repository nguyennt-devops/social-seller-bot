import { useEffect, useId, useRef, useState } from "react";
import { CalendarDays, Check, ChevronDown } from "lucide-react";
import type { RevenuePeriod } from "./types";
import "./revenue-period.css";

export default function RevenuePeriodSelect({
  value,
  options,
  change,
}: {
  value: RevenuePeriod;
  options: { value: RevenuePeriod; label: string }[];
  change: (value: RevenuePeriod) => void;
}) {
  const [open, setOpen] = useState(false);
  const [active, setActive] = useState(0);
  const root = useRef<HTMLDivElement>(null);
  const trigger = useRef<HTMLButtonElement>(null);
  const listId = useId();
  const selected = options.findIndex((option) => option.value === value);
  useEffect(() => {
    if (!open) return;
    const outside = (event: Event) => {
      if (event.target instanceof Node && !root.current?.contains(event.target))
        setOpen(false);
    };
    document.addEventListener("pointerdown", outside);
    document.addEventListener("focusin", outside);
    return () => {
      document.removeEventListener("pointerdown", outside);
      document.removeEventListener("focusin", outside);
    };
  }, [open]);
  function choose(index: number) {
    change(options[index].value);
    setOpen(false);
    trigger.current?.focus();
  }
  return (
    <div className="revenue-period-select" ref={root}>
      <button
        type="button"
        ref={trigger}
        className="revenue-period-trigger"
        role="combobox"
        aria-label="Khoảng thời gian doanh thu"
        aria-haspopup="listbox"
        aria-expanded={open}
        aria-controls={open ? listId : undefined}
        aria-activedescendant={open ? `${listId}-${active}` : undefined}
        onClick={() => {
          setActive(selected);
          setOpen(!open);
        }}
        onKeyDown={(event) => {
          if (event.ctrlKey || event.metaKey || event.altKey) return;
          if (event.key === "Tab") {
            setOpen(false);
            return;
          }
          if (event.key === "Escape") {
            if (open) {
              event.preventDefault();
              event.stopPropagation();
              setOpen(false);
            }
            return;
          }
          if (
            ["ArrowDown", "ArrowUp", "Home", "End", "Enter", " "].includes(
              event.key,
            )
          ) {
            event.preventDefault();
            if (event.key === "Enter" || event.key === " ") {
              if (open) choose(active);
              else {
                setActive(selected);
                setOpen(true);
              }
            } else {
              setActive(
                event.key === "Home"
                  ? 0
                  : event.key === "End"
                    ? options.length - 1
                    : !open
                      ? selected
                      : (active +
                          (event.key === "ArrowDown" ? 1 : -1) +
                          options.length) %
                        options.length,
              );
              setOpen(true);
            }
            return;
          }
          const match = options.findIndex((option) =>
            option.label
              .toLocaleLowerCase("vi-VN")
              .startsWith(event.key.toLocaleLowerCase("vi-VN")),
          );
          if (event.key.length === 1 && match !== -1) {
            event.preventDefault();
            if (open) setActive(match);
            else choose(match);
          }
        }}
      >
        <CalendarDays
          size={14}
          className="revenue-period-calendar"
          aria-hidden="true"
        />
        <span>{options[selected].label}</span>
        <ChevronDown
          size={14}
          className="revenue-period-chevron"
          aria-hidden="true"
        />
      </button>
      {open && (
        <ul
          id={listId}
          role="listbox"
          aria-label="Khoảng thời gian doanh thu"
          className="revenue-period-menu"
        >
          {options.map((option, index) => (
            <li
              id={`${listId}-${index}`}
              key={option.value}
              role="option"
              aria-selected={option.value === value}
              className={`revenue-period-option ${active === index ? "active" : ""}`}
              onPointerMove={() => setActive(index)}
              onMouseDown={(event) => event.preventDefault()}
              onClick={() => choose(index)}
            >
              <span>{option.label}</span>
              {option.value === value && <Check size={14} aria-hidden="true" />}
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}
