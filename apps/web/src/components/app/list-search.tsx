"use client";

import * as React from "react";
import { inputClass } from "@/components/ui";
import { cn } from "@/lib/utils";

export const SEARCH_MAX = 100;

function normalise(value: string): string {
  return value.normalize("NFKD").replace(/[̀-ͯ]/g, "").toLowerCase();
}

export function filterBySearch<T>(
  rows: readonly T[],
  term: string,
  fields: (row: T) => Array<string | null | undefined>,
): T[] {
  const words = normalise(term).split(/\s+/).filter(Boolean);
  if (words.length === 0) return [...rows];
  return rows.filter((row) => {
    const text = normalise(fields(row).filter(Boolean).join(" "));
    return words.every((word) => text.includes(word));
  });
}

export function ListSearch({
  value,
  onChange,
  label,
  placeholder,
  className,
}: Readonly<{
  value: string;
  onChange: (value: string) => void;
  label: string;
  placeholder: string;
  className?: string;
}>) {
  const id = React.useId();
  return (
    <div role="search" className={cn("relative w-full", className)}>
      <label className="sr-only" htmlFor={id}>
        {label}
      </label>
      <input
        id={id}
        type="search"
        value={value}
        maxLength={SEARCH_MAX}
        placeholder={placeholder}
        autoComplete="off"
        onChange={(event) => onChange(event.target.value.slice(0, SEARCH_MAX))}
        onKeyDown={(event) => {
          if (event.key === "Escape" && value) {
            event.preventDefault();
            onChange("");
          }
        }}
        className={cn(inputClass, "h-10 pr-16")}
      />
      {value ? (
        <button
          type="button"
          onClick={() => onChange("")}
          className="absolute right-1.5 top-1/2 -translate-y-1/2 rounded px-2 py-1 text-xs text-muted-foreground hover:bg-muted hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
        >
          Clear
        </button>
      ) : null}
    </div>
  );
}
