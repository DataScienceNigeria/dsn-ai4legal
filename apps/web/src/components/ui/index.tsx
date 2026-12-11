"use client";

import Link from "next/link";
import * as React from "react";
import { createPortal } from "react-dom";

import { AMOUNT_PATTERN, cn, groupDigits } from "@/lib/utils";

export function Card({
  className,
  ...props
}: React.HTMLAttributes<HTMLDivElement>) {
  return (
    <div
      className={cn(
        "overflow-hidden rounded-lg border bg-card text-card-foreground",
        className,
      )}
      {...props}
    />
  );
}

export function CardHeader({
  title,
  subtitle,
  actions,
  className,
}: Readonly<{
  title: React.ReactNode;
  subtitle?: React.ReactNode;
  actions?: React.ReactNode;
  className?: string;
}>) {
  return (
    <div
      className={cn(
        "flex flex-col gap-2 border-b px-4 py-3.5 sm:flex-row sm:items-center sm:justify-between sm:gap-4 sm:px-5",
        className,
      )}
    >
      <div className="min-w-0">
        <div className="text-base font-semibold leading-snug">{title}</div>
        {subtitle ? (
          <div className="mt-1 max-w-reading text-sm leading-relaxed text-muted-foreground">
            {subtitle}
          </div>
        ) : null}
      </div>
      {actions ? (
        <div className="flex shrink-0 flex-wrap items-center gap-2">
          {actions}
        </div>
      ) : null}
    </div>
  );
}

export function CardBody({
  className,
  ...props
}: React.HTMLAttributes<HTMLDivElement>) {
  return <div className={cn("p-4 sm:p-5", className)} {...props} />;
}

type ButtonProps = React.ButtonHTMLAttributes<HTMLButtonElement> & {
  variant?: "default" | "primary" | "dark" | "ghost" | "destructive";
  size?: "sm" | "md";
  ref?: React.Ref<HTMLButtonElement>;
  /* The action this button started is still running. It spins and stops
     taking clicks, so a model call that takes twenty seconds reads as work in
     progress rather than a button that did nothing and wants pressing again. */
  loading?: boolean;
};

export function Button({
  className,
  variant = "default",
  size = "md",
  loading = false,
  disabled,
  children,
  ...props
}: ButtonProps) {
  return (
    <button
      disabled={disabled || loading}
      aria-busy={loading || undefined}
      className={cn(
        "inline-flex items-center justify-center gap-1.5 whitespace-nowrap rounded-md border font-medium transition-colors",
        "focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-offset-1 focus-visible:ring-offset-background",
        "disabled:cursor-not-allowed disabled:opacity-45",
        size === "sm" ? "h-8 rounded-md px-3 text-xs" : "h-9 px-3.5 text-sm",
        variant === "default" && "border-border bg-card hover:bg-muted",
        variant === "primary" &&
          "border-brand bg-brand text-brand-foreground hover:brightness-110",
        variant === "dark" &&
          "border-foreground bg-foreground text-background hover:opacity-90",
        variant === "ghost" &&
          "border-transparent bg-transparent hover:bg-muted",
        variant === "destructive" &&
          "border-destructive bg-destructive text-destructive-foreground hover:brightness-110",
        loading && "disabled:cursor-progress disabled:opacity-80",
        className,
      )}
      {...props}
    >
      {loading ? (
        <span
          aria-hidden
          className="h-3.5 w-3.5 shrink-0 animate-spin rounded-full border-2 border-current border-t-transparent"
        />
      ) : null}
      {children}
    </button>
  );
}

export type Tone = "neutral" | "good" | "warn" | "bad" | "novel" | "info";

/*
  Every pill carries a word, never colour alone. branding.md rules out green
  and red as the only status axis, so amber and indigo do real work here.
*/
export function Pill({
  tone = "neutral",
  className,
  children,
}: Readonly<{
  tone?: Tone;
  className?: string;
  children: React.ReactNode;
}>) {
  return (
    <span
      className={cn(
        "inline-flex h-6 items-center whitespace-nowrap rounded-md border px-2 text-2xs font-medium",
        tone === "neutral" && "border-border bg-muted text-muted-foreground",
        tone === "good" && "border-primary/30 bg-primary/10 text-primary",
        tone === "warn" &&
          "border-warning/40 bg-warning/15 text-warning-foreground dark:text-warning",
        tone === "bad" &&
          "border-destructive/30 bg-destructive/10 text-destructive",
        tone === "novel" &&
          "border-secondary/30 bg-secondary/10 text-secondary",
        tone === "info" && "border-info/30 bg-info/10 text-info",
        className,
      )}
    >
      {children}
    </span>
  );
}

export function Field({
  label,
  hint,
  error,
  required,
  children,
}: Readonly<{
  label: React.ReactNode;
  hint?: string | null;
  error?: string | null;
  required?: boolean;
  children: React.ReactNode;
}>) {
  return (
    <label className="block">
      <div className="mb-1.5 flex flex-wrap items-baseline gap-1.5">
        <span className="text-sm font-medium">{label}</span>
        {required ? (
          <span className="text-2xs text-muted-foreground">required</span>
        ) : null}
      </div>
      {children}
      {hint && !error ? (
        <div className="mt-1 text-xs text-muted-foreground">{hint}</div>
      ) : null}
      {error ? (
        <div className="mt-1 flex items-start gap-1 text-xs text-destructive">
          <span aria-hidden>&#9888;</span>
          <span>{error}</span>
        </div>
      ) : null}
    </label>
  );
}

export const inputClass =
  "w-full rounded-md border bg-card px-3 py-2 text-sm text-foreground placeholder:text-muted-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring";

export function Input(props: React.InputHTMLAttributes<HTMLInputElement>) {
  return (
    <input {...props} className={cn(inputClass, "h-10", props.className)} />
  );
}

/*
  A number typed with its thousands grouped as it is entered, so 1000000 reads
  as 1,000,000 before it is submitted. The value handed back carries no commas.
  A keystroke the amount rule refuses is not taken, and the field says why
  under itself rather than appearing not to work.
*/
export function NumberInput({
  value,
  onValueChange,
  className,
  ...props
}: Readonly<
  Omit<
    React.InputHTMLAttributes<HTMLInputElement>,
    "type" | "value" | "onChange"
  > & {
    value: string;
    onValueChange: (raw: string) => void;
  }
>) {
  const ref = React.useRef<HTMLInputElement>(null);
  const caret = React.useRef<number | null>(null);
  const [refused, setRefused] = React.useState(false);
  const shown = groupDigits(value);

  React.useLayoutEffect(() => {
    const field = ref.current;
    if (field === null || caret.current === null) return;
    let kept = 0;
    let position = 0;
    while (position < shown.length && kept < caret.current) {
      if (shown[position] !== ",") kept += 1;
      position += 1;
    }
    field.setSelectionRange(position, position);
    caret.current = null;
  }, [shown]);

  return (
    <div className="flex-1 space-y-1">
      <input
        {...props}
        ref={ref}
        type="text"
        inputMode="decimal"
        autoComplete="off"
        value={shown}
        onChange={(event) => {
          const typed = event.target.value;
          const raw = typed.replaceAll(",", "").trim();
          if (!AMOUNT_PATTERN.test(raw)) {
            setRefused(true);
            return;
          }
          setRefused(false);
          const before = typed.slice(
            0,
            event.target.selectionStart ?? typed.length,
          );
          caret.current = before.replaceAll(",", "").length;
          onValueChange(raw);
        }}
        aria-invalid={refused || props["aria-invalid"]}
        className={cn(inputClass, "h-10 w-full tabular-nums", className)}
      />
      {refused ? (
        <p role="status" className="text-xs text-destructive">
          Digits only, with up to two decimal places and no more than thirteen
          before the point.
        </p>
      ) : null}
    </div>
  );
}

/*
  A password field nobody can read is a password field people mistype, and a
  mistyped password at a step-up looks exactly like a refusal. The reveal is a
  button rather than a checkbox so it reaches the keyboard in the same tab
  order as the field it belongs to, and it says which state it is in rather
  than relying on the icon alone.
*/
export function PasswordInput({
  className,
  ...props
}: Readonly<Omit<React.InputHTMLAttributes<HTMLInputElement>, "type">>) {
  const [visible, setVisible] = React.useState(false);

  return (
    <div className="relative">
      <input
        {...props}
        type={visible ? "text" : "password"}
        className={cn(inputClass, "h-10 pr-11", className)}
      />
      <button
        type="button"
        onClick={() => setVisible((previous) => !previous)}
        aria-pressed={visible}
        aria-label={visible ? "Hide the password" : "Show the password"}
        title={visible ? "Hide the password" : "Show the password"}
        className="absolute inset-y-0 right-0 flex w-10 items-center justify-center rounded-r-md text-muted-foreground transition-colors hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
      >
        <svg
          viewBox="0 0 24 24"
          fill="none"
          stroke="currentColor"
          strokeWidth="1.6"
          strokeLinecap="round"
          strokeLinejoin="round"
          aria-hidden="true"
          className="h-[1.15rem] w-[1.15rem]"
        >
          <path d="M2 12s3.6-6.5 10-6.5S22 12 22 12s-3.6 6.5-10 6.5S2 12 2 12Z" />
          <circle cx="12" cy="12" r="2.75" />
          {visible ? <path d="m4 20 16-16" /> : null}
        </svg>
      </button>
    </div>
  );
}

export function Textarea(props: React.ComponentProps<"textarea">) {
  return (
    <textarea
      {...props}
      className={cn(inputClass, "min-h-[6rem]", props.className)}
    />
  );
}

export function Select(props: React.SelectHTMLAttributes<HTMLSelectElement>) {
  return (
    <select {...props} className={cn(inputClass, "h-10", props.className)} />
  );
}

export function Tabs({
  tabs,
  active,
  onChange,
  panelIdPrefix,
}: Readonly<{
  tabs: { id: string; label: string; badge?: number }[];
  active: string;
  onChange: (id: string) => void;
  panelIdPrefix?: string;
}>) {
  const tabRefs = React.useRef<Array<HTMLButtonElement | null>>([]);

  function selectTab(index: number) {
    const next = tabs[index];
    if (!next) return;
    onChange(next.id);
    tabRefs.current[index]?.focus();
  }

  return (
    <div
      className="-mx-4 flex items-center gap-1 overflow-x-auto border-b px-4 sm:mx-0 sm:px-0"
      role="tablist"
    >
      {tabs.map((tab, index) => (
        <button
          key={tab.id}
          ref={(element) => {
            tabRefs.current[index] = element;
          }}
          id={panelIdPrefix ? `${panelIdPrefix}-${tab.id}-tab` : undefined}
          role="tab"
          aria-selected={active === tab.id}
          aria-controls={
            panelIdPrefix ? `${panelIdPrefix}-${tab.id}-panel` : undefined
          }
          tabIndex={active === tab.id ? 0 : -1}
          onClick={() => onChange(tab.id)}
          onKeyDown={(event) => {
            let next: number | null = null;
            if (event.key === "ArrowRight") next = (index + 1) % tabs.length;
            else if (event.key === "ArrowLeft")
              next = (index - 1 + tabs.length) % tabs.length;
            else if (event.key === "Home") next = 0;
            else if (event.key === "End") next = tabs.length - 1;
            if (next === null) return;
            event.preventDefault();
            selectTab(next);
          }}
          className={cn(
            "-mb-px flex h-10 shrink-0 items-center gap-1.5 whitespace-nowrap border-b-2 px-3 text-sm font-medium transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-offset-1 focus-visible:ring-offset-background",
            active === tab.id
              ? "border-brand text-brand"
              : "border-transparent text-muted-foreground hover:text-foreground",
          )}
        >
          {tab.label}
          {tab.badge ? (
            <span className="rounded-sm bg-muted px-1 text-2xs text-muted-foreground">
              {tab.badge}
            </span>
          ) : null}
        </button>
      ))}
    </div>
  );
}

/*
  A figure on a dashboard is a question, and the answer is a list somewhere
  else. Where a `href` is given the whole tile becomes the link to that list,
  rather than leaving the reader to work out which menu item holds the records
  behind the number.
*/
export function Kpi({
  label,
  value,
  detail,
  tone = "neutral",
  href,
}: Readonly<{
  label: string;
  value: React.ReactNode;
  detail?: React.ReactNode;
  tone?: Tone;
  href?: string;
}>) {
  const body = (
    <>
      <div className="flex items-baseline gap-1.5">
        <span className="text-sm text-muted-foreground">{label}</span>
        {href ? (
          <span
            aria-hidden
            className="text-xs text-muted-foreground opacity-0 transition-opacity group-hover:opacity-100"
          >
            &rarr;
          </span>
        ) : null}
      </div>
      <div
        className={cn(
          "mt-1.5 text-3xl font-semibold leading-none tracking-tight",
          tone === "bad" && "text-destructive",
          tone === "warn" && "text-warning",
          tone === "good" && "text-primary",
        )}
      >
        {value}
      </div>
      {detail ? (
        <div className="mt-2 text-xs text-muted-foreground">{detail}</div>
      ) : null}
    </>
  );

  if (!href) {
    return <div className="rounded-lg border bg-card p-4 sm:p-5">{body}</div>;
  }

  return (
    <Link
      href={href}
      className="group block rounded-lg border bg-card p-4 text-foreground no-underline transition-colors hover:border-heading sm:p-5"
    >
      {body}
    </Link>
  );
}

export function Empty({
  title,
  detail,
}: Readonly<{ title: string; detail?: string }>) {
  return (
    <div className="px-4 py-12 text-center">
      <div className="text-sm font-medium">{title}</div>
      {detail ? (
        <div className="mx-auto mt-1.5 max-w-reading text-sm text-muted-foreground">
          {detail}
        </div>
      ) : null}
    </div>
  );
}

export function Spinner({ label = "Loading" }: Readonly<{ label?: string }>) {
  return (
    <div className="flex items-center gap-2.5 px-4 py-10 text-sm text-muted-foreground">
      <span className="h-4 w-4 animate-spin rounded-full border-2 border-border border-t-brand" />
      {label}
    </div>
  );
}

type ModalEntry = { panel: HTMLElement; returnTo: Element | null };

const modalStack: ModalEntry[] = [];
let backgroundLocked = false;
let backgroundOverflow: string | null = null;
let inertedRoots: Array<{
  element: HTMLElement;
  inert: string | null;
  hidden: string | null;
}> = [];

function focusablesIn(container: HTMLElement): HTMLElement[] {
  const found = Array.from(
    container.querySelectorAll<HTMLElement>(
      'a[href], button:not([disabled]), input:not([disabled]):not([type="hidden"]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])',
    ),
  ).filter((item) => item.getClientRects().length > 0);
  const radioGroups = new Map<string, HTMLInputElement>();
  for (const item of found) {
    if (
      item instanceof HTMLInputElement &&
      item.type === "radio" &&
      item.name
    ) {
      const kept = radioGroups.get(item.name);
      if (!kept || (item.checked && !kept.checked))
        radioGroups.set(item.name, item);
    }
  }
  return found.filter(
    (item) =>
      !(
        item instanceof HTMLInputElement &&
        item.type === "radio" &&
        item.name
      ) || radioGroups.get(item.name) === item,
  );
}

function lockBackground(panel: HTMLElement) {
  if (backgroundLocked || typeof document === "undefined") return;
  backgroundLocked = true;
  backgroundOverflow = document.body.style.overflow;
  document.body.style.overflow = "hidden";
  for (const child of Array.from(document.body.children) as HTMLElement[]) {
    if (["SCRIPT", "STYLE", "LINK"].includes(child.tagName)) continue;
    if (child === panel || child.contains(panel)) continue;
    inertedRoots.push({
      element: child,
      inert: child.getAttribute("inert"),
      hidden: child.getAttribute("aria-hidden"),
    });
    child.setAttribute("inert", "");
    child.setAttribute("aria-hidden", "true");
  }
}

function unlockBackground() {
  if (!backgroundLocked) return;
  backgroundLocked = false;
  for (const entry of inertedRoots) {
    if (entry.inert === null) entry.element.removeAttribute("inert");
    else entry.element.setAttribute("inert", entry.inert);
    if (entry.hidden === null) entry.element.removeAttribute("aria-hidden");
    else entry.element.setAttribute("aria-hidden", entry.hidden);
  }
  inertedRoots = [];
  if (backgroundOverflow !== null) {
    document.body.style.overflow = backgroundOverflow;
    backgroundOverflow = null;
  }
}

function focusFirstField(panel: HTMLElement) {
  const field = panel.querySelector<HTMLElement>(
    "input:not([type='hidden']), select, textarea",
  );
  (
    field ??
    panel.querySelector<HTMLElement>("button:not([data-dismiss])") ??
    panel
  ).focus();
}

function focusPanel(panel: HTMLElement) {
  panel.focus();
}

function useDialogTrap<T extends HTMLElement>(
  panelRef: React.RefObject<T | null>,
  open: boolean,
  dismissible: boolean,
  onClose: () => void,
  focusInitial: (panel: HTMLElement) => void,
) {
  const closeRef = React.useRef(onClose);
  closeRef.current = onClose;
  const dismissibleRef = React.useRef(dismissible);
  dismissibleRef.current = dismissible;

  React.useEffect(() => {
    if (!open) return undefined;
    const panel = panelRef.current as HTMLElement | null;
    if (!panel) return undefined;
    const entry: ModalEntry = { panel, returnTo: document.activeElement };
    modalStack.push(entry);
    lockBackground(panel);
    focusInitial(panel);
    const onKey = (event: KeyboardEvent) => {
      if (modalStack[modalStack.length - 1] !== entry) return;
      if (event.key === "Escape") {
        if (dismissibleRef.current) closeRef.current();
        return;
      }
      if (event.key !== "Tab") return;
      const items = focusablesIn(panel);
      if (items.length === 0) {
        event.preventDefault();
        panel.focus();
        return;
      }
      const first = items[0];
      const last = items[items.length - 1];
      const inside = panel.contains(document.activeElement);
      if (event.shiftKey && (!inside || document.activeElement === first)) {
        event.preventDefault();
        last.focus();
      } else if (
        !event.shiftKey &&
        (!inside || document.activeElement === last)
      ) {
        event.preventDefault();
        first.focus();
      }
    };
    document.addEventListener("keydown", onKey);
    return () => {
      document.removeEventListener("keydown", onKey);
      const at = modalStack.indexOf(entry);
      if (at >= 0) modalStack.splice(at, 1);
      if (modalStack.length === 0) unlockBackground();
      const target = entry.returnTo;
      if (!(target instanceof HTMLElement) || !target.isConnected) return;
      if (target.getClientRects().length > 0) {
        target.focus();
        return;
      }
      const menu = target.closest<HTMLElement>("[role='menu']");
      const trigger = menu?.id
        ? document.querySelector<HTMLElement>(
            `[aria-controls="${CSS.escape(menu.id)}"]`,
          )
        : null;
      trigger?.focus();
    };
  }, [open, panelRef, focusInitial]);
}

/*
  Shown over everything while a long request runs, so nobody clicks away or
  submits twice. The request is one call, so the steps advance by elapsed time
  as an estimate of where the server is, not as reported progress.
*/
export function WorkingModal({
  open,
  title,
  steps,
}: Readonly<{
  open: boolean;
  title: string;
  steps: ReadonlyArray<{ label: string; after: number }>;
}>) {
  const [seconds, setSeconds] = React.useState(0);
  const panelRef = React.useRef<HTMLDivElement>(null);

  React.useEffect(() => {
    if (!open) return undefined;
    setSeconds(0);
    const started = Date.now();
    const timer = window.setInterval(
      () => setSeconds(Math.floor((Date.now() - started) / 1000)),
      500,
    );
    return () => window.clearInterval(timer);
  }, [open]);

  useDialogTrap(panelRef, open, false, () => undefined, focusPanel);

  if (!open || typeof document === "undefined") return null;
  const current = steps.reduce(
    (index, step, position) => (seconds >= step.after ? position : index),
    0,
  );

  return createPortal(
    <div className="fixed inset-0 z-[60] flex items-center justify-center bg-background/80 p-4 backdrop-blur-sm">
      <div
        ref={panelRef}
        tabIndex={-1}
        role="alertdialog"
        aria-modal="true"
        aria-busy="true"
        aria-labelledby="working-title"
        className="w-full max-w-sm rounded-lg border border-border bg-card p-6 shadow-lg focus:outline-none"
      >
        <div className="flex items-center gap-3">
          <span className="h-5 w-5 shrink-0 animate-spin rounded-full border-2 border-border border-t-brand" />
          <h2
            id="working-title"
            className="text-base font-semibold text-foreground"
          >
            {title}
          </h2>
        </div>
        <ol className="mt-5 space-y-2.5 text-sm" aria-live="polite">
          {steps.map((step, position) => (
            <li
              key={step.label}
              className={cn(
                "flex items-center gap-2.5",
                position < current && "text-muted-foreground",
                position === current && "font-medium text-foreground",
                position > current && "text-muted-foreground",
              )}
            >
              <span
                aria-hidden="true"
                className={cn(
                  "flex h-5 w-5 shrink-0 items-center justify-center text-xs",
                  position < current && "text-primary",
                  position === current && "animate-pulse text-brand",
                  position > current && "text-muted-foreground",
                )}
              >
                {position < current
                  ? "\u2713"
                  : position === current
                    ? "\u25CF"
                    : "\u25CB"}
              </span>
              <span className="sr-only">
                {position < current
                  ? "Done"
                  : position === current
                    ? "In progress"
                    : "Waiting"}
                :
              </span>
              {step.label}
            </li>
          ))}
        </ol>
        <p className="mt-5 text-xs text-muted-foreground">
          {seconds}s. This usually takes under 20 seconds. Keep this page open.
        </p>
      </div>
    </div>,
    document.body,
  );
}

export function DataState({
  loading,
  errorMessage,
  errorTitle = "That view is not available to you",
  isEmpty,
  emptyTitle = "Nothing in this view",
  emptyDetail,
  children,
}: Readonly<{
  loading: boolean;
  errorMessage?: string | null;
  errorTitle?: string;
  isEmpty: boolean;
  emptyTitle?: string;
  emptyDetail?: string;
  children: React.ReactNode;
}>) {
  if (loading) return <Spinner />;
  if (errorMessage) return <Empty title={errorTitle} detail={errorMessage} />;
  if (isEmpty) return <Empty title={emptyTitle} detail={emptyDetail} />;
  return <>{children}</>;
}

/*
  One screen, one obvious next step. Where a screen has several things you can
  do, only the next one is a filled button; the rest go behind More. Seven
  buttons of equal weight is the same as none, because nothing among them says
  which one you came here to press.

  The menu is drawn in a portal at viewport coordinates rather than absolutely
  inside its own row. A table that scrolls sideways sets `overflow-x: auto`,
  and a box with overflow on one axis clips the other too, so a menu on the
  last row was cut off by its own table and the reader had to scroll a table
  sideways to read a menu. Nothing inside the table can position out of it, so
  the menu leaves the table.

  It opens upward when there is not room below, for the same reason.
*/
export function More({
  children,
  label = "More",
}: Readonly<{ children: React.ReactNode; label?: string }>) {
  const [open, setOpen] = React.useState(false);
  const [at, setAt] = React.useState<{
    top: number;
    left: number;
    room: number;
    up: boolean;
  } | null>(null);
  const trigger = React.useRef<HTMLButtonElement>(null);
  const menuId = React.useId();
  const menu = React.useRef<HTMLDivElement>(null);
  const [mounted, setMounted] = React.useState(false);

  React.useEffect(() => setMounted(true), []);

  /*
    The menu wants its right edge under the button's, but a button near the
    left of a narrow screen would put the menu's left edge off it, which read
    as truncated labels rather than as a menu in the wrong place. The width is
    measured rather than assumed, because the panel sizes to its longest item.
  */
  const place = React.useCallback(() => {
    const button = trigger.current;
    if (!button) return;
    const rect = button.getBoundingClientRect();
    const below = globalThis.innerHeight - rect.bottom;
    const up = below < 220 && rect.top > below;
    const margin = 8;
    const room = globalThis.innerWidth - margin * 2;
    const width = Math.min(
      menu.current?.getBoundingClientRect().width || room,
      room,
    );
    setAt({
      top: up ? rect.top - 6 : rect.bottom + 6,
      left: Math.min(
        Math.max(margin, rect.right - width),
        globalThis.innerWidth - margin - width,
      ),
      room,
      up,
    });
  }, []);

  /*
    Laid out before the paint, and from inside the portal, so the first frame
    is already in the right place: the panel has to exist to be measured.
  */
  React.useLayoutEffect(() => {
    if (!open) return;
    place();
    const frame = globalThis.requestAnimationFrame(() => {
      menu.current
        ?.querySelector<HTMLElement>("a[href], button:not([disabled])")
        ?.focus();
    });
    return () => globalThis.cancelAnimationFrame(frame);
  }, [open, place]);

  React.useEffect(() => {
    if (!open) return;
    function away(event: MouseEvent) {
      const target = event.target as Node;
      if (!trigger.current?.contains(target) && !menu.current?.contains(target))
        setOpen(false);
    }
    function escape(event: KeyboardEvent) {
      if (event.key === "Escape") {
        setOpen(false);
        trigger.current?.focus();
      }
    }
    document.addEventListener("mousedown", away);
    document.addEventListener("keydown", escape);
    globalThis.addEventListener("scroll", place, true);
    globalThis.addEventListener("resize", place);
    return () => {
      document.removeEventListener("mousedown", away);
      document.removeEventListener("keydown", escape);
      globalThis.removeEventListener("scroll", place, true);
      globalThis.removeEventListener("resize", place);
    };
  }, [open, place]);

  return (
    <>
      <Button
        ref={trigger}
        aria-expanded={open}
        aria-haspopup="menu"
        aria-controls={menuId}
        onClick={() => setOpen((was) => !was)}
      >
        {label}
        <span aria-hidden className="text-xs">
          &#9662;
        </span>
      </Button>
      {/*
        Mounted while closed, only hidden. A menu row that opens a dialog owns
        that dialog's state; unmounting the rows when the menu closed, which a
        click on the row does, took the dialog down in the same click, so
        "Propose a change" and "Playbook" opened nothing.
      */}
      {mounted
        ? createPortal(
            <div
              ref={menu}
              id={menuId}
              role="menu"
              tabIndex={-1}
              hidden={!open}
              onClick={() => setOpen(false)}
              onKeyDown={(event) => {
                if (!open) return;
                if (event.key === "Escape") {
                  event.preventDefault();
                  setOpen(false);
                  trigger.current?.focus();
                  return;
                }
                if (event.key === "Tab") {
                  setOpen(false);
                  trigger.current?.focus();
                  return;
                }
                if (
                  !["ArrowDown", "ArrowUp", "Home", "End"].includes(event.key)
                )
                  return;
                const panel = menu.current;
                if (!panel) return;
                const items = focusablesIn(panel);
                if (items.length === 0) return;
                event.preventDefault();
                const atIndex = items.indexOf(
                  document.activeElement as HTMLElement,
                );
                let next = 0;
                if (event.key === "ArrowDown")
                  next = atIndex < 0 ? 0 : (atIndex + 1) % items.length;
                else if (event.key === "ArrowUp")
                  next =
                    atIndex < 0
                      ? items.length - 1
                      : (atIndex - 1 + items.length) % items.length;
                else if (event.key === "End") next = items.length - 1;
                items[next].focus();
              }}
              style={{
                top: at ? at.top : 0,
                left: at ? at.left : 0,
                maxWidth: at ? at.room : undefined,
                visibility: at ? undefined : "hidden",
                transform: at?.up ? "translateY(-100%)" : undefined,
              }}
              /*
                Children are laid out as menu rows whatever they are, so a
                component that renders its own trigger button can be dropped in
                without knowing it is inside a menu.

                The hover rule is `[&_button:hover]`, not `[&_button]:hover`.
                The second reads as "when this menu is hovered, every button in
                it", which lit the whole menu up at once and told the reader
                nothing about what they were about to press.
              */
              className="fixed z-50 flex w-max min-w-[14rem] flex-col gap-0.5 rounded-lg border bg-popover p-1.5 shadow-lg [&[hidden]]:hidden [&_a]:w-full [&_button]:h-9 [&_button]:w-full [&_button]:justify-start [&_button]:border-transparent [&_button]:bg-transparent [&_button]:font-normal [&_button:hover]:bg-muted"
            >
              {children}
            </div>,
            document.body,
          )
        : null}
    </>
  );
}

export function MenuItem({
  onClick,
  href,
  tone = "default",
  children,
}: Readonly<{
  onClick?: () => void;
  href?: string;
  tone?: "default" | "destructive";
  children: React.ReactNode;
}>) {
  const style = cn(
    "flex w-full items-center gap-2 rounded-md px-2.5 py-2 text-left text-sm no-underline transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-offset-1 focus-visible:ring-offset-background",
    tone === "destructive"
      ? "text-destructive hover:bg-destructive/10"
      : "text-foreground hover:bg-muted",
  );
  if (href) {
    return (
      <Link role="menuitem" href={href} className={style}>
        {children}
      </Link>
    );
  }
  return (
    <button role="menuitem" type="button" onClick={onClick} className={style}>
      {children}
    </button>
  );
}

/*
  A short, fixed set of filters reads better as chips than as a select. The
  options are visible without opening anything, the current one is obvious, and
  choosing is one press rather than three.
*/
export function Chips({
  options,
  active,
  onChange,
  label = "Filter",
}: Readonly<{
  options: { id: string; label: string; count?: number }[];
  active: string;
  onChange: (id: string) => void;
  label?: string;
}>) {
  return (
    <div
      className="flex flex-wrap items-center gap-1.5"
      role="group"
      aria-label={label}
    >
      {options.map((option) => {
        const on = option.id === active;
        return (
          <button
            key={option.id}
            type="button"
            aria-pressed={on}
            onClick={() => onChange(option.id)}
            className={cn(
              "inline-flex h-8 items-center gap-1.5 whitespace-nowrap rounded-full border px-3.5 text-xs font-medium transition-colors",
              "focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-offset-1 focus-visible:ring-offset-background",
              on
                ? "border-brand bg-brand text-brand-foreground"
                : "border-border bg-card text-muted-foreground hover:bg-muted hover:text-foreground",
            )}
          >
            {option.label}
            {typeof option.count === "number" ? (
              <span
                className={cn("text-2xs", on ? "opacity-80" : "opacity-70")}
              >
                {option.count}
              </span>
            ) : null}
          </button>
        );
      })}
    </div>
  );
}

export type TimelineStep = {
  id: string;
  title: string;
  detail?: React.ReactNode;
  meta?: React.ReactNode;
  state: "done" | "current" | "pending" | "failed";
  action?: React.ReactNode;
};

/*
  A chain is a sequence, and a table does not say sequence. The spine carries
  the order, the node carries the state, and what is waiting on you is the only
  node that is filled.
*/
export function Timeline({ steps }: Readonly<{ steps: TimelineStep[] }>) {
  return (
    <ol className="space-y-0">
      {steps.map((step, index) => (
        <li
          key={step.id}
          className="relative grid grid-cols-[1.75rem_minmax(0,1fr)] gap-x-3"
        >
          {index < steps.length - 1 ? (
            <span
              aria-hidden
              className={cn(
                "absolute left-[0.8125rem] top-7 w-px",
                "h-[calc(100%-1.25rem)]",
                step.state === "done" ? "bg-primary/45" : "bg-border",
              )}
            />
          ) : null}
          <span
            aria-hidden
            className={cn(
              "z-10 mt-0.5 flex h-7 w-7 items-center justify-center rounded-full border text-2xs font-semibold",
              step.state === "done" &&
                "border-primary bg-primary text-primary-foreground",
              step.state === "current" &&
                "border-brand bg-brand text-brand-foreground",
              step.state === "failed" &&
                "border-destructive bg-destructive text-destructive-foreground",
              step.state === "pending" &&
                "border-border bg-muted text-muted-foreground",
            )}
          >
            {step.state === "done"
              ? "\u2713"
              : step.state === "failed"
                ? "\u2715"
                : index + 1}
          </span>
          <div className="min-w-0 pb-6 last:pb-0">
            <div className="flex flex-wrap items-baseline justify-between gap-x-4 gap-y-1">
              <div
                className={cn(
                  "text-sm font-medium",
                  step.state === "pending" && "text-muted-foreground",
                  step.state === "current" && "text-brand",
                )}
              >
                {step.title}
              </div>
              {step.meta ? (
                <div className="text-xs text-muted-foreground">{step.meta}</div>
              ) : null}
            </div>
            {step.detail ? (
              <div className="mt-1 text-xs leading-relaxed text-muted-foreground">
                {step.detail}
              </div>
            ) : null}
            {step.action ? <div className="mt-2.5">{step.action}</div> : null}
          </div>
        </li>
      ))}
    </ol>
  );
}

export type Stage = {
  id: string;
  label: string;
  /** What this stage is waiting for, or what satisfied it. */
  detail?: string;
  state: "done" | "current" | "pending" | "skipped";
  /** Shown under the track when this is the stage in hand. */
  action?: React.ReactNode;
};

/*
  Where a thing is in its life, and what moves it on, in one place.

  The vertical Timeline answers "what happened in this chain". This answers
  "where are we and what now", which is the question somebody opening a matter
  asks first and had to answer from a status pill and a header button that was
  a different button every visit.

  The action lives under the track rather than in the page header. A single
  primary button that becomes Generate, then Route for approval, then Request a
  signature is three buttons wearing one position: the reader has to read it
  every time to find out what it is now, and pressing it out of habit does
  something they did not intend. Here the position is stable and says which
  stage it belongs to.
*/
export function Stepper({
  stages,
  note,
}: Readonly<{ stages: Stage[]; note?: React.ReactNode }>) {
  const current = stages.find((stage) => stage.state === "current");

  return (
    <div className="rounded-lg border bg-card">
      <ol className="flex items-start gap-1 overflow-x-auto px-4 pb-1 pt-4 sm:px-5 sm:pt-5">
        {stages.map((stage, index) => (
          <li key={stage.id} className="flex min-w-0 flex-1 items-start gap-1">
            <div
              title={stage.detail}
              className="flex min-w-[5.5rem] flex-1 flex-col items-center gap-1.5 px-1 text-center"
            >
              <span
                className={cn(
                  "flex h-7 w-7 shrink-0 items-center justify-center rounded-full border text-2xs font-semibold",
                  stage.state === "done" &&
                    "border-primary bg-primary text-primary-foreground",
                  /*
                    Amber, not the organisation's own hue. On EqualyzAI brand
                    and primary are both green, so the stage in hand and the
                    stages already finished were the same colour and the track
                    said only how far along it was, not where to look.
                  */
                  stage.state === "current" &&
                    "border-warning bg-warning text-warning-foreground",
                  stage.state === "skipped" &&
                    "border-dashed border-border text-muted-foreground",
                  stage.state === "pending" &&
                    "border-border bg-muted text-muted-foreground",
                )}
              >
                {stage.state === "done"
                  ? "\u2713"
                  : stage.state === "skipped"
                    ? "\u2013"
                    : index + 1}
              </span>
              <span
                className={cn(
                  "text-2xs leading-tight",
                  stage.state === "current" &&
                    "font-semibold text-warning-foreground dark:text-warning",
                  stage.state !== "current" &&
                    stage.state !== "done" &&
                    "text-muted-foreground",
                )}
              >
                {stage.label}
              </span>
            </div>
            {index < stages.length - 1 ? (
              <span
                aria-hidden
                className={cn(
                  "mt-3.5 h-px min-w-2 flex-1",
                  stage.state === "done" ? "bg-primary/45" : "bg-border",
                )}
              />
            ) : null}
          </li>
        ))}
      </ol>

      {current || note ? (
        <div className="mt-3 flex flex-wrap items-center justify-between gap-x-6 gap-y-3 border-t px-4 py-3.5 sm:px-5">
          <div className="min-w-0 text-sm">
            {current ? (
              <>
                <span className="font-medium">{current.label}</span>
                {current.detail ? (
                  <span className="text-muted-foreground">
                    {" "}
                    {current.detail}
                  </span>
                ) : null}
              </>
            ) : (
              <span className="text-muted-foreground">{note}</span>
            )}
            {current && note ? (
              <div className="mt-0.5 text-xs text-muted-foreground">{note}</div>
            ) : null}
          </div>
          {current?.action ? (
            <div className="flex flex-wrap items-center gap-2">
              {current.action}
            </div>
          ) : null}
        </div>
      ) : null}
    </div>
  );
}

/*
  Two of three signatures is a fraction, and a fraction reads faster as an arc
  than as three rows you have to count.
*/
export function Ring({
  done,
  total,
  label,
  detail,
}: Readonly<{
  done: number;
  total: number;
  label?: string;
  detail?: React.ReactNode;
}>) {
  const safeTotal = Math.max(total, 1);
  const fraction = Math.min(Math.max(done / safeTotal, 0), 1);
  const radius = 26;
  const circumference = 2 * Math.PI * radius;
  const complete = done >= total && total > 0;

  return (
    <div className="flex items-center gap-4">
      <svg
        viewBox="0 0 64 64"
        className="h-16 w-16 shrink-0 -rotate-90"
        role="img"
        aria-label={`${done} of ${total}`}
      >
        <circle
          cx="32"
          cy="32"
          r={radius}
          fill="none"
          strokeWidth="6"
          className="stroke-muted"
        />
        <circle
          cx="32"
          cy="32"
          r={radius}
          fill="none"
          strokeWidth="6"
          strokeLinecap="round"
          strokeDasharray={`${circumference * fraction} ${circumference}`}
          className={complete ? "stroke-primary" : "stroke-brand"}
        />
      </svg>
      <div className="min-w-0">
        <div className="text-lg font-semibold leading-tight">
          {done} of {total}
        </div>
        {label ? <div className="text-sm font-medium">{label}</div> : null}
        {detail ? (
          <div className="mt-0.5 text-xs text-muted-foreground">{detail}</div>
        ) : null}
      </div>
    </div>
  );
}

export function PageTitle({
  title,
  subtitle,
  actions,
}: Readonly<{
  title: React.ReactNode;
  subtitle?: React.ReactNode;
  actions?: React.ReactNode;
}>) {
  /*
    One wrapping row rather than a breakpoint. A screen with two actions and a
    screen with seven need the break at different widths, and picking a single
    one starved the title on the busy screens: the heading was squeezed to a
    column narrow enough to wrap its own identifier a character at a time. The
    title keeps a floor it cannot be compressed past, and the actions drop to
    their own line when what is left will not hold them.
  */
  return (
    <div className="flex flex-wrap items-start justify-between gap-x-6 gap-y-3">
      <div className="min-w-full flex-1 sm:min-w-[20rem]">
        <h1 className="text-2xl font-semibold tracking-tight text-heading sm:text-3xl">
          {title}
        </h1>
        {subtitle ? (
          <div className="mt-2 max-w-reading text-base leading-relaxed text-muted-foreground">
            {subtitle}
          </div>
        ) : null}
      </div>
      {actions ? (
        <div className="flex flex-wrap items-center gap-2">{actions}</div>
      ) : null}
    </div>
  );
}

/*
  A refusal is shown as a refusal. It is never rendered as an empty answer,
  because an output without sources is a failed call, not a low-confidence one.
*/
function textOf(node: React.ReactNode): string {
  if (node === null || node === undefined || typeof node === "boolean") return "";
  if (typeof node === "string" || typeof node === "number") return String(node);
  if (Array.isArray(node)) return node.map(textOf).join("");
  if (React.isValidElement<{ children?: React.ReactNode }>(node)) return textOf(node.props.children);
  return "";
}

/*
  A banner closed by the reader stays closed until what it says changes, so a
  new refusal after another attempt is shown even if the last one was closed.
*/
function useDismissed(signature: string): [boolean, () => void] {
  const [closed, setClosed] = React.useState<string | null>(null);
  return [closed === signature, () => setClosed(signature)];
}

function DismissButton({ onClick }: Readonly<{ onClick: () => void }>) {
  return (
    <button
      type="button"
      aria-label="Close this message"
      onClick={onClick}
      className="-mr-1 -mt-1 shrink-0 rounded-md p-1 text-sm leading-none text-muted-foreground hover:bg-foreground/5 hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
    >
      <span aria-hidden>&#10005;</span>
    </button>
  );
}

export function Refusal({
  title,
  reason,
  reasons,
}: Readonly<{ title: string; reason?: string | null; reasons?: string[] }>) {
  const [closed, close] = useDismissed(`${title}|${reason ?? ""}|${(reasons ?? []).join("|")}`);
  if (closed) return null;
  return (
    <div className="rounded-lg border border-destructive/30 bg-destructive/5 p-4 sm:p-5">
      <div className="flex items-start justify-between gap-3">
        <div className="flex items-center gap-2 text-base font-semibold text-destructive">
          <span aria-hidden>&#9940;</span>
          {title}
        </div>
        <DismissButton onClick={close} />
      </div>
      {reason ? (
        <p className="mt-1.5 text-sm leading-relaxed">{reason}</p>
      ) : null}
      {reasons?.length ? (
        <ul className="mt-2 space-y-1 text-sm">
          {reasons.map((item) => (
            <li key={item} className="flex gap-2">
              <span className="text-destructive" aria-hidden>
                &bull;
              </span>
              <span>{item}</span>
            </li>
          ))}
        </ul>
      ) : null}
    </div>
  );
}

export function Notice({
  tone = "info",
  title,
  children,
}: Readonly<{
  tone?: Tone;
  title?: string;
  children?: React.ReactNode;
}>) {
  const [closed, close] = useDismissed(`${tone}|${title ?? ""}|${textOf(children)}`);
  if (closed) return null;
  return (
    <div
      className={cn(
        "flex items-start gap-3 rounded-lg border p-3 sm:p-3.5",
        tone === "warn" && "border-warning/40 bg-warning/10",
        tone === "info" && "border-info/30 bg-info/5",
        tone === "good" && "border-primary/30 bg-primary/5",
        tone === "novel" && "border-secondary/30 bg-secondary/5",
        tone === "bad" && "border-destructive/30 bg-destructive/5",
        tone === "neutral" && "border-border bg-muted",
      )}
    >
      <div className="min-w-0 flex-1">
        {title ? <div className="text-sm font-semibold">{title}</div> : null}
        {children ? (
          <div className={cn("text-sm leading-relaxed", title && "mt-1")}>
            {children}
          </div>
        ) : null}
      </div>
      <DismissButton onClick={close} />
    </div>
  );
}

export function Mono({
  children,
  className,
  title,
}: Readonly<{
  children: React.ReactNode;
  className?: string;
  title?: string;
}>) {
  return (
    <span
      title={title}
      className={cn(
        "font-mono text-2xs tracking-tight text-muted-foreground",
        className,
      )}
    >
      {children}
    </span>
  );
}

/*
  The header offset is zero, not the height of the page header. Every table
  sits inside .table-scroll, and overflow-x: auto makes the browser compute
  overflow-y: auto with it, so that box is the scrollport a sticky child
  measures against. A 4rem offset there did not hold the header below the page
  header; it pushed the header 4rem below its own place in the table and let
  the first row show through the gap.
*/
export function Row({
  cols,
  head,
  stickyLast = false,
  className,
  children,
}: Readonly<{
  cols: string;
  head?: boolean;
  stickyLast?: boolean;
  className?: string;
  children: React.ReactNode;
}>) {
  const role = head ? "columnheader" : "cell";
  const count = React.Children.count(children);
  const cells = React.Children.map(children, (child, index) => {
    const pinned = index === 0 || (stickyLast && index === count - 1);
    if (pinned) {
      const inner = React.isValidElement<{ className?: string }>(child)
        ? React.cloneElement(child, { className: cn(child.props.className, "min-w-0") })
        : child;
      return (
        <div role={role} className="row-pin flex min-w-0 items-center self-stretch">
          {inner}
        </div>
      );
    }
    if (!React.isValidElement(child)) return child;
    const interactive =
      child.type === Link || child.type === "a" || child.type === "button";
    if (typeof child.type === "string" && !interactive) {
      return React.cloneElement(child, { role } as Partial<never>);
    }
    return child;
  });
  return (
    <div
      role="row"
      style={{ gridTemplateColumns: cols, "--row-py": head ? "0.75rem" : "0.875rem" } as React.CSSProperties}
      className={cn(
        "grid items-center gap-3 px-4 py-[var(--row-py)] sm:gap-4 sm:px-5",
        head
          ? "sticky top-0 z-10 border-b bg-muted text-xs font-medium uppercase tracking-wide text-muted-foreground"
          : "border-b text-sm hover:bg-muted/30",
        stickyLast && "row-sticky-last",
        className,
      )}
    >
      {cells}
    </div>
  );
}

/*
  One dialog serves every write action in the workspace. Only the topmost open
  dialog traps focus or answers Escape. Opening remembers the element that had
  focus and closing returns focus to it. Escape closes it, the backdrop closes
  it, and the body stops scrolling while it is open.
*/
export function Modal({
  open,
  title,
  subtitle,
  onClose,
  footer,
  width = "md",
  dismissible = true,
  children,
}: Readonly<{
  open: boolean;
  title: string;
  subtitle?: React.ReactNode;
  onClose: () => void;
  footer?: React.ReactNode;
  width?: "sm" | "md" | "lg";
  dismissible?: boolean;
  children: React.ReactNode;
}>) {
  const panel = React.useRef<HTMLDialogElement>(null);

  /*
    Some dialogs are a step in a piece of work rather than a thing to look at.
    Losing one to a stray click on the page behind it leaves the reader with no
    idea whether what they started is still happening, so those are dismissed
    deliberately, through their own controls or the close button, and not by
    clicking away or by Escape.

    Focus is placed once, when the dialog opens, and on the first field rather
    than the first focusable node. In document order that node is the close
    control in the header, so focusing it put the caret on the dismiss button
    of a form somebody had just been asked to fill in. The trap hook holds
    onClose in a ref, so an inline arrow from a call site does not re-run it on
    every keystroke.
  */
  useDialogTrap(panel, open, dismissible, onClose, focusFirstField);

  if (!open || typeof document === "undefined") return null;

  /*
    Portalled to the body. Rendered in place, a dialog opened from the sidebar
    sat inside the sidebar's stacking context, and the page's sticky headers
    painted over it.
  */
  return createPortal(
    <div className="fixed inset-0 z-50 flex items-start justify-center overflow-y-auto p-4 sm:items-center sm:p-6">
      {dismissible ? (
        <button
          type="button"
          aria-label="Close this dialog"
          className="fixed inset-0 cursor-default bg-background/80 backdrop-blur-sm focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-inset"
          onClick={onClose}
        />
      ) : (
        <div className="fixed inset-0 bg-background/80 backdrop-blur-sm" />
      )}
      <dialog
        ref={panel}
        open
        tabIndex={-1}
        aria-modal="true"
        aria-label={title}
        className={cn(
          "relative w-full rounded-lg border bg-card text-card-foreground shadow-lg focus:outline-none",
          width === "sm" && "max-w-md",
          width === "md" && "max-w-2xl",
          width === "lg" && "max-w-4xl",
        )}
      >
        <div className="flex items-start justify-between gap-4 border-b px-5 py-4">
          <div className="min-w-0">
            <div className="text-base font-semibold">{title}</div>
            {subtitle ? (
              <div className="mt-1 max-w-reading text-sm leading-relaxed text-muted-foreground">
                {subtitle}
              </div>
            ) : null}
          </div>
          <Button
            size="sm"
            variant="ghost"
            onClick={onClose}
            aria-label="Close"
            data-dismiss
          >
            &#10005;
          </Button>
        </div>
        {React.Children.toArray(children).length ? (
          <div className="max-h-[70vh] space-y-4 overflow-y-auto p-5">
            {children}
          </div>
        ) : null}
        {footer ? (
          <div className="flex flex-wrap items-center justify-end gap-2 border-t bg-muted/30 px-5 py-3.5">
            {footer}
          </div>
        ) : null}
      </dialog>
    </div>,
    document.body,
  );
}

/*
  A confirmation for the actions that cannot be taken back. It insists on a
  reason wherever the API insists on one, so the refusal arrives before the
  request rather than after it.
*/
export function Confirm({
  open,
  title,
  detail,
  confirmLabel = "Confirm",
  destructive,
  reasonLabel,
  busy,
  error,
  onCancel,
  onConfirm,
}: Readonly<{
  open: boolean;
  title: string;
  detail?: React.ReactNode;
  confirmLabel?: string;
  destructive?: boolean;
  reasonLabel?: string;
  busy?: boolean;
  error?: string | null;
  onCancel: () => void;
  onConfirm: (reason: string) => void;
}>) {
  const [reason, setReason] = React.useState("");

  React.useEffect(() => {
    if (open) setReason("");
  }, [open]);

  const blocked = Boolean(reasonLabel) && reason.trim().length === 0;

  return (
    <Modal
      open={open}
      title={title}
      subtitle={detail}
      width="sm"
      onClose={onCancel}
      footer={
        <>
          <Button onClick={onCancel} disabled={busy}>
            Cancel
          </Button>
          <Button
            variant={destructive ? "destructive" : "primary"}
            disabled={blocked}
            loading={busy}
            onClick={() => onConfirm(reason.trim())}
          >
            {confirmLabel}
          </Button>
        </>
      }
    >
      {reasonLabel ? (
        <Field label={reasonLabel} required hint="Recorded on the audit trail.">
          <Textarea
            value={reason}
            onChange={(event) => setReason(event.target.value)}
          />
        </Field>
      ) : null}
      {error ? (
        <Refusal title="That action was refused" reason={error} />
      ) : null}
    </Modal>
  );
}

/* A row of write actions, hidden entirely when the role cannot use any. */
export function Actions({ children }: Readonly<{ children: React.ReactNode }>) {
  return <div className="flex flex-wrap items-center gap-2">{children}</div>;
}

export function KeyValue({
  rows,
}: Readonly<{ rows: readonly (readonly [string, React.ReactNode])[] }>) {
  return (
    <div className="space-y-2.5 text-sm">
      {rows.map(([label, value]) => (
        <div key={label} className="flex justify-between gap-3">
          <span className="text-muted-foreground">{label}</span>
          <span className="min-w-0 text-right font-medium">{value}</span>
        </div>
      ))}
    </div>
  );
}

export function Pagination({
  page,
  pageSize,
  total,
  noun,
  onPage,
}: Readonly<{
  page: number;
  pageSize: number;
  total: number;
  noun: string;
  onPage: (page: number) => void;
}>) {
  const pages = Math.max(1, Math.ceil(total / pageSize));
  if (pages === 1) return null;
  const first = (page - 1) * pageSize + 1;
  const last = Math.min(page * pageSize, total);
  return (
    <nav
      aria-label={`${noun} pages`}
      className="flex flex-col items-center gap-3 pt-2 text-sm text-muted-foreground sm:flex-row sm:justify-between"
    >
      <span aria-live="polite">
        Showing {first} to {last} of {total} {noun}
      </span>
      <div className="flex items-center gap-2">
        <Button size="sm" disabled={page <= 1} onClick={() => onPage(page - 1)}>
          Previous
        </Button>
        <span className="px-1 text-foreground">
          Page {page} of {pages}
        </span>
        <Button
          size="sm"
          disabled={page >= pages}
          onClick={() => onPage(page + 1)}
        >
          Next
        </Button>
      </div>
    </nav>
  );
}

export const PAGE_SIZE = 25;

export function usePaged<T>(rows: readonly T[], pageSize = PAGE_SIZE) {
  const [page, setPage] = React.useState(1);
  React.useEffect(() => setPage(1), [rows]);
  const pages = Math.max(1, Math.ceil(rows.length / pageSize));
  const current = Math.min(page, pages);
  return {
    page: current,
    setPage,
    pageSize,
    total: rows.length,
    pageRows: rows.slice((current - 1) * pageSize, current * pageSize),
  };
}

export function FilterBar({ children }: Readonly<{ children: React.ReactNode }>) {
  return (
    <div className="flex flex-col gap-3 md:flex-row md:flex-wrap md:items-center md:justify-between">
      {children}
    </div>
  );
}

export function FilterSelect({
  label,
  value,
  onChange,
  options,
}: Readonly<{
  label: string;
  value: string;
  onChange: (value: string) => void;
  options: { id: string; label: string }[];
}>) {
  const id = React.useId();
  return (
    <div className="flex items-center gap-2">
      <label htmlFor={id} className="whitespace-nowrap text-xs font-medium text-muted-foreground">
        {label}
      </label>
      <select
        id={id}
        value={value}
        onChange={(event) => onChange(event.target.value)}
        className={cn(inputClass, "h-8 w-auto rounded-full py-0 pl-3.5 pr-8 text-xs")}
      >
        {options.map((option) => (
          <option key={option.id} value={option.id}>
            {option.label}
          </option>
        ))}
      </select>
    </div>
  );
}

export function DataTable({
  minWidth,
  label,
  children,
}: Readonly<{
  minWidth: string;
  label?: string;
  children: React.ReactNode;
}>) {
  return (
    <div role="table" aria-label={label} className="table-scroll">
      <div style={{ minWidth }}>{children}</div>
    </div>
  );
}
