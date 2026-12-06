import {
  useEffect,
  useId,
  useLayoutEffect,
  useRef,
  useState,
  type CSSProperties,
  type KeyboardEvent,
  type ReactNode,
} from "react";
import { Check, ChevronDown } from "lucide-react";
import { useReducedMotion } from "framer-motion";
import "./GlideSelect.css";

export type GlideSelectOption = {
  value: string;
  label: string;
  tag?: string;
};

type GlideSelectProps = {
  options: Array<GlideSelectOption | string>;
  value?: string;
  defaultValue?: string;
  onChange?: (value: string, option: GlideSelectOption) => void;
  placeholder?: string;
  showTags?: boolean;
  accentColor?: string;
  surfaceColor?: string;
  highlightColor?: string;
  textColor?: string;
  size?: "sm" | "md" | "lg";
  radius?: number;
  menuWidth?: number;
  placement?: "top" | "bottom";
  align?: "left" | "right";
  disabled?: boolean;
  ariaLabel: string;
  prefix?: ReactNode;
  className?: string;
};

function normalizeOptions(options: Array<GlideSelectOption | string>): GlideSelectOption[] {
  return options.map((option) =>
    typeof option === "string" ? { value: option, label: option } : option,
  );
}

export default function GlideSelect({
  options,
  value,
  defaultValue,
  onChange,
  placeholder = "Select",
  showTags = true,
  accentColor = "var(--app-accent)",
  surfaceColor = "var(--app-surface-elevated)",
  highlightColor = "var(--app-surface-hover)",
  textColor = "var(--app-text)",
  size = "md",
  radius = 8,
  menuWidth = 190,
  placement = "bottom",
  align = "left",
  disabled = false,
  ariaLabel,
  prefix,
  className = "",
}: GlideSelectProps) {
  const items = normalizeOptions(options);
  const [uncontrolledValue, setUncontrolledValue] = useState(defaultValue ?? "");
  const selectedValue = value ?? uncontrolledValue;
  const selectedIndex = items.findIndex((option) => option.value === selectedValue);
  const [open, setOpen] = useState(false);
  const [mounted, setMounted] = useState(false);
  const [activeIndex, setActiveIndex] = useState<number | null>(null);
  const [side, setSide] = useState(placement);
  const rootRef = useRef<HTMLDivElement>(null);
  const triggerRef = useRef<HTMLButtonElement>(null);
  const menuRef = useRef<HTMLDivElement>(null);
  const closeTimer = useRef<number | undefined>(undefined);
  const typeahead = useRef("");
  const typeaheadTimer = useRef<number | undefined>(undefined);
  const id = useId();
  const reducedMotion = useReducedMotion();
  const rowHeight = size === "lg" ? 40 : size === "sm" ? 28 : 32;

  const closeMenu = (restoreFocus = false) => {
    setOpen(false);
    setActiveIndex(null);
    if (restoreFocus) triggerRef.current?.focus({ preventScroll: true });
  };

  const openMenu = (keyboard = false) => {
    if (disabled || items.length === 0) return;
    window.clearTimeout(closeTimer.current);
    setMounted(true);
    setOpen(true);
    setActiveIndex(selectedIndex >= 0 ? selectedIndex : keyboard ? 0 : null);
  };

  useEffect(() => {
    if (!mounted || open) return undefined;
    closeTimer.current = window.setTimeout(
      () => setMounted(false),
      reducedMotion ? 0 : 130,
    );
    return () => window.clearTimeout(closeTimer.current);
  }, [mounted, open, reducedMotion]);

  useLayoutEffect(() => {
    if (!open || !rootRef.current || !menuRef.current) return;
    const root = rootRef.current.getBoundingClientRect();
    const menuHeight = menuRef.current.offsetHeight;
    const fitsBelow = root.bottom + menuHeight + 8 <= window.innerHeight;
    const fitsAbove = root.top - menuHeight - 8 >= 0;
    setSide(
      placement === "bottom" && !fitsBelow && fitsAbove
        ? "top"
        : placement === "top" && !fitsAbove && fitsBelow
          ? "bottom"
          : placement,
    );
  }, [open, placement, items.length]);

  useEffect(() => {
    if (!open) return undefined;
    const handleOutsidePointer = (event: PointerEvent) => {
      if (rootRef.current && !rootRef.current.contains(event.target as Node)) {
        closeMenu();
      }
    };
    document.addEventListener("pointerdown", handleOutsidePointer, true);
    return () => document.removeEventListener("pointerdown", handleOutsidePointer, true);
  }, [open]);

  useEffect(
    () => () => {
      window.clearTimeout(closeTimer.current);
      window.clearTimeout(typeaheadTimer.current);
    },
    [],
  );

  const selectOption = (index: number) => {
    const option = items[index];
    if (!option) return;
    if (option.value !== selectedValue) {
      if (value === undefined) setUncontrolledValue(option.value);
      onChange?.(option.value, option);
    }
    closeMenu(true);
  };

  const handleKeyDown = (event: KeyboardEvent<HTMLButtonElement>) => {
    const current = activeIndex ?? (selectedIndex >= 0 ? selectedIndex : 0);
    if (!open) {
      if (["Enter", " ", "ArrowDown", "ArrowUp"].includes(event.key)) {
        event.preventDefault();
        openMenu(true);
      }
      return;
    }

    if (event.key === "ArrowDown" || event.key === "ArrowUp") {
      event.preventDefault();
      const direction = event.key === "ArrowDown" ? 1 : -1;
      setActiveIndex((index) =>
        index === null
          ? current
          : (index + direction + items.length) % items.length,
      );
    } else if (event.key === "Home" || event.key === "End") {
      event.preventDefault();
      setActiveIndex(event.key === "Home" ? 0 : items.length - 1);
    } else if (event.key === "Enter" || event.key === " ") {
      event.preventDefault();
      selectOption(activeIndex ?? current);
    } else if (event.key === "Escape") {
      event.preventDefault();
      closeMenu(true);
    } else if (event.key === "Tab") {
      closeMenu();
    } else if (event.key.length === 1 && !event.ctrlKey && !event.metaKey && !event.altKey) {
      typeahead.current += event.key.toLocaleLowerCase();
      window.clearTimeout(typeaheadTimer.current);
      typeaheadTimer.current = window.setTimeout(() => {
        typeahead.current = "";
      }, 500);
      const start = activeIndex ?? current;
      const match = Array.from({ length: items.length }, (_, offset) =>
        (start + offset + 1) % items.length,
      ).find((index) =>
        items[index].label.toLocaleLowerCase().startsWith(typeahead.current),
      );
      if (match !== undefined) setActiveIndex(match);
    }
  };

  const customProperties = {
    "--gs-accent": accentColor,
    "--gs-surface": surfaceColor,
    "--gs-highlight": highlightColor,
    "--gs-text": textColor,
    "--gs-radius": `${radius}px`,
    "--gs-menu-width": `${menuWidth}px`,
    "--gs-row-height": `${rowHeight}px`,
  } as CSSProperties;

  return (
    <div
      ref={rootRef}
      className={`glide-select${className ? ` ${className}` : ""}`}
      data-open={open ? "" : undefined}
      data-size={size}
      data-disabled={disabled ? "" : undefined}
      style={customProperties}
    >
      <button
        ref={triggerRef}
        type="button"
        className="glide-select__trigger"
        role="combobox"
        aria-label={ariaLabel}
        aria-haspopup="listbox"
        aria-expanded={open}
        aria-controls={`${id}-options`}
        aria-activedescendant={
          open && activeIndex !== null ? `${id}-option-${activeIndex}` : undefined
        }
        disabled={disabled}
        onClick={() => (open ? closeMenu() : openMenu())}
        onKeyDown={handleKeyDown}
      >
        {prefix}
        <span className="glide-select__trigger-label" data-empty={selectedIndex < 0 ? "" : undefined}>
          {selectedIndex >= 0 ? items[selectedIndex].label : placeholder}
        </span>
        <ChevronDown className="glide-select__chevron" size={14} aria-hidden="true" />
      </button>
      {mounted && (
        <div
          ref={menuRef}
          className="glide-select__menu"
          data-open={open ? "" : undefined}
          data-side={side}
          data-align={align}
          style={{ transformOrigin: `${side === "bottom" ? "top" : "bottom"} ${align}` }}
        >
          <div
            id={`${id}-options`}
            className="glide-select__list"
            role="listbox"
            aria-label={ariaLabel}
            style={{ "--gs-option-count": items.length } as CSSProperties}
          >
            <span
              className="glide-select__highlight"
              aria-hidden="true"
              data-visible={activeIndex !== null ? "" : undefined}
              style={{
                transform: `translateY(${Math.max(activeIndex ?? selectedIndex, 0) * (rowHeight + 1)}px)`,
              }}
            />
            {items.map((option, index) => (
              <button
                key={option.value}
                id={`${id}-option-${index}`}
                type="button"
                role="option"
                aria-selected={index === selectedIndex}
                className="glide-select__option"
                onPointerEnter={() => setActiveIndex(index)}
                onClick={() => selectOption(index)}
              >
                <span className="glide-select__option-label">{option.label}</span>
                {showTags && option.tag && (
                  <span className="glide-select__tag">{option.tag}</span>
                )}
                <Check
                  className="glide-select__check"
                  size={14}
                  aria-hidden="true"
                  data-visible={index === selectedIndex ? "" : undefined}
                />
              </button>
            ))}
          </div>
        </div>
      )}
    </div>
  );
}
