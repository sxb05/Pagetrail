import { useEffect, useId, useState, type ReactNode } from "react";
import { ChevronDown } from "lucide-react";
import "./BranchedMenu.css";

export type BranchedMenuEntry = {
  value: string;
  label: string;
  icon?: ReactNode;
};

export type BranchedMenuGroup = {
  label: string;
  children?: BranchedMenuEntry[];
  value?: string;
};

type BranchedMenuProps = {
  items: BranchedMenuGroup[];
  activeValue: string;
  onSelect: (value: string, item: BranchedMenuEntry) => void;
  defaultOpen?: number[];
  className?: string;
};

export default function BranchedMenu({
  items,
  activeValue,
  onSelect,
  defaultOpen = [0],
  className = "",
}: BranchedMenuProps) {
  const [openGroups, setOpenGroups] = useState(() => new Set(defaultOpen));
  const id = useId();
  const activeGroup = items.findIndex((group) =>
    group.children?.some((child) => child.value === activeValue),
  );

  useEffect(() => {
    if (activeGroup < 0) return;
    setOpenGroups((current) => new Set(current).add(activeGroup));
  }, [activeGroup]);

  const toggleGroup = (index: number) => {
    setOpenGroups((current) => {
      const next = new Set(current);
      if (next.has(index)) next.delete(index);
      else next.add(index);
      return next;
    });
  };

  return (
    <nav
      className={`branched-menu${className ? ` ${className}` : ""}`}
      aria-label="Workspace navigation"
    >
      {items.map((group, index) => {
        const children = group.children ?? [];
        const expanded = openGroups.has(index);
        const selectedIndex = children.findIndex((child) => child.value === activeValue);
        const sectionId = `${id}-group-${index}`;
        return (
          <section
            className="branched-menu__group"
            data-open={expanded ? "" : undefined}
            key={group.value ?? group.label}
          >
            <button
              className="branched-menu__heading"
              type="button"
              aria-expanded={expanded}
              aria-controls={sectionId}
              onClick={() => toggleGroup(index)}
            >
              <span>{group.label}</span>
              <ChevronDown size={14} aria-hidden="true" />
            </button>
            <div
              className="branched-menu__collapse"
              id={sectionId}
              aria-hidden={!expanded}
            >
              <div className="branched-menu__branch-list">
                <span
                  className="branched-menu__active-rail"
                  aria-hidden="true"
                  style={{
                    transform: `translateY(${Math.max(0, selectedIndex) * 38}px)`,
                    opacity: expanded && selectedIndex >= 0 ? 1 : 0,
                  }}
                />
                {children.map((child) => {
                  const active = child.value === activeValue;
                  return (
                    <button
                      className="branched-menu__item"
                      type="button"
                      key={child.value}
                      aria-current={active ? "page" : undefined}
                      tabIndex={expanded ? 0 : -1}
                      onClick={() => onSelect(child.value, child)}
                    >
                      {child.icon}
                      <span>{child.label}</span>
                    </button>
                  );
                })}
              </div>
            </div>
          </section>
        );
      })}
    </nav>
  );
}
