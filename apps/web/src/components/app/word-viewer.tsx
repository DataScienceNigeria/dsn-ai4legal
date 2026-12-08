"use client";

import * as React from "react";

import { Button, Refusal, Spinner } from "@/components/ui";
import { download, getToken } from "@/lib/api";
import { cn } from "@/lib/utils";

/*
  A read-only view of the Word file the platform holds. Editing happens in
  Google Drive; this only shows the file, so what is read here is exactly what
  is approved and signed. docx-preview renders the .docx in the browser with
  its numbering, styles, tables, headers and footers, and is loaded only when a
  document is opened.
*/
const ZOOM_KEY = "dsn-lai-word-viewer-zoom";

function clampZoom(value: number): number {
  if (!Number.isFinite(value)) return 100;
  return Math.min(200, Math.max(50, Math.round(value / 10) * 10));
}

class NotWordFile extends Error {
  constructor(readonly isPdf: boolean) {
    super(
      isPdf
        ? "This is a PDF. The viewer shows Word files, so download it to read it."
        : "This file is not a Word document, so the viewer cannot show it.",
    );
  }
}

async function fetchWordFile(
  source: string,
  onSource: (kind: string | null) => void,
): Promise<Blob> {
  const base = process.env.NEXT_PUBLIC_API_BASE_URL ?? "http://localhost:8000";
  const response = await fetch(`${base}/api/v1${source}`, {
    headers: { Authorization: `Bearer ${getToken() ?? ""}` },
  });
  if (!response.ok) throw new Error(`The document could not be fetched (${response.status}).`);
  onSource(response.headers.get("X-Template-Source"));

  const blob = await response.blob();
  const header = new Uint8Array(await blob.slice(0, 5).arrayBuffer());
  const isZip =
    header[0] === 0x50 && header[1] === 0x4b && header[2] === 0x03 && header[3] === 0x04;
  if (isZip) return blob;

  const isPdf = String.fromCodePoint(...header.slice(0, 5)) === "%PDF-";
  throw new NotWordFile(isPdf);
}


export function WordViewer({
  source,
  documentName,
  onSource,
  downloadable = true,
  height = "60vh",
}: Readonly<{
  source: string;
  documentName: string;
  onSource?: (kind: string | null) => void;
  downloadable?: boolean;
  height?: string;
}>) {
  const mountRef = React.useRef<HTMLElement>(null);
  const [state, setState] = React.useState<"loading" | "ready" | "failed">("loading");
  const [message, setMessage] = React.useState<string | null>(null);
  const [fullscreen, setFullscreen] = React.useState(false);
  const [extension, setExtension] = React.useState("docx");
  const [zoom, setZoom] = React.useState(100);
  const [zoomReady, setZoomReady] = React.useState(false);
  const sourceRef = React.useRef(onSource);
  sourceRef.current = onSource;

  React.useEffect(() => {
    try {
      const stored = Number(globalThis.sessionStorage.getItem(ZOOM_KEY));
      if (stored) setZoom(clampZoom(stored));
    } catch {
      // A browser that refuses storage still gets the viewer at 100 percent.
    }
    setZoomReady(true);
  }, []);

  React.useEffect(() => {
    if (!zoomReady) return;
    try {
      globalThis.sessionStorage.setItem(ZOOM_KEY, String(zoom));
    } catch {
      // The zoom still applies for this view of the document.
    }
  }, [zoom, zoomReady]);

  React.useEffect(() => {
    if (state !== "ready") return;
    const sheets = mountRef.current?.querySelector<HTMLElement>(".docx-sheets");
    sheets?.style.setProperty("zoom", String(zoom / 100));
  }, [zoom, state]);

  function naturalSheetSize() {
    const sheet = mountRef.current?.querySelector<HTMLElement>(".docx-sheet");
    if (!sheet) return null;
    const rect = sheet.getBoundingClientRect();
    const scale = zoom / 100 || 1;
    return { width: rect.width / scale, height: rect.height / scale };
  }

  function fitToWidth() {
    const mount = mountRef.current;
    const sheets = mount?.querySelector<HTMLElement>(".docx-sheets");
    const size = naturalSheetSize();
    if (!mount || !sheets || !size || size.width === 0) return;
    const style = globalThis.getComputedStyle(sheets);
    const padding =
      Number.parseFloat(style.paddingLeft) + Number.parseFloat(style.paddingRight);
    setZoom(clampZoom(((mount.clientWidth - padding) / size.width) * 100));
  }

  function fitToPage() {
    const mount = mountRef.current;
    const sheets = mount?.querySelector<HTMLElement>(".docx-sheets");
    const size = naturalSheetSize();
    if (!mount || !sheets || !size || size.height === 0) return;
    const style = globalThis.getComputedStyle(sheets);
    const padding =
      Number.parseFloat(style.paddingTop) + Number.parseFloat(style.paddingBottom);
    setZoom(clampZoom(((mount.clientHeight - padding) / size.height) * 100));
  }

  function viewerKeys(event: React.KeyboardEvent<HTMLElement>) {
    if (!event.ctrlKey && !event.metaKey) return;
    if (event.key === "+" || event.key === "=") {
      event.preventDefault();
      setZoom((previous) => clampZoom(previous + 10));
    } else if (event.key === "-" || event.key === "_") {
      event.preventDefault();
      setZoom((previous) => clampZoom(previous - 10));
    } else if (event.key === "0") {
      event.preventDefault();
      setZoom(100);
    }
  }

  const scope = `docx-${React.useId().replaceAll(/[^a-zA-Z0-9]/g, "")}`;

  React.useEffect(() => {
    let cancelled = false;
    const target = mountRef.current;

    async function render() {
      setState("loading");
      setMessage(null);
      setExtension("docx");
      try {
        const [blob, { renderAsync }] = await Promise.all([
          fetchWordFile(source, (kind) => sourceRef.current?.(kind)),
          import("docx-preview"),
        ]);
        if (cancelled || !target) return;
        target.replaceChildren();
        await renderAsync(blob, target, undefined, {
          className: scope,
          inWrapper: true,
          breakPages: true,
          ignoreLastRenderedPageBreak: true,
          renderHeaders: true,
          renderFooters: true,
          renderFootnotes: true,
          renderEndnotes: true,
          useBase64URL: true,
        });
        target.querySelector(`.${scope}-wrapper`)?.classList.add("docx-sheets");
        for (const sheet of target.querySelectorAll(`section.${scope}`)) {
          sheet.classList.add("docx-sheet");
        }
        if (!cancelled) setState("ready");
      } catch (exception) {
        if (cancelled) return;
        if (exception instanceof NotWordFile && exception.isPdf) setExtension("pdf");
        setState("failed");
        setMessage(
          exception instanceof Error ? exception.message : "The document could not be shown.",
        );
      }
    }

    void render();
    return () => {
      cancelled = true;
      target?.replaceChildren();
    };
  }, [source, scope]);

  React.useEffect(() => {
    if (!fullscreen) return undefined;
    const onKey = (event: KeyboardEvent) => {
      if (event.key === "Escape") setFullscreen(false);
    };
    document.addEventListener("keydown", onKey);
    const previous = document.body.style.overflow;
    document.body.style.overflow = "hidden";
    return () => {
      document.removeEventListener("keydown", onKey);
      document.body.style.overflow = previous;
    };
  }, [fullscreen]);

  return (
    <div
      className={cn(
        "space-y-2 p-3 sm:p-4",
        fullscreen && "fixed inset-0 z-50 overflow-auto bg-background",
      )}
    >
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex flex-wrap items-center gap-2">
          <Button
            size="sm"
            className="min-h-11"
            aria-label="Zoom out"
            onClick={() => setZoom((previous) => clampZoom(previous - 10))}
          >
            Zoom out
          </Button>
          <span aria-live="polite" className="min-w-16 text-center text-sm tabular-nums">
            Zoom {zoom}%
          </span>
          <Button
            size="sm"
            className="min-h-11"
            aria-label="Zoom in"
            onClick={() => setZoom((previous) => clampZoom(previous + 10))}
          >
            Zoom in
          </Button>
          <Button size="sm" className="min-h-11" onClick={() => setZoom(100)}>
            Reset
          </Button>
          <Button size="sm" className="min-h-11" onClick={fitToWidth}>
            Fit to width
          </Button>
          <Button size="sm" className="min-h-11" onClick={fitToPage}>
            Fit to page
          </Button>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <Button
            size="sm"
            className="min-h-11"
            aria-pressed={fullscreen}
            onClick={() => setFullscreen((previous) => !previous)}
            title={fullscreen ? "Leave full screen, or press escape" : "Use the whole window"}
          >
            {fullscreen ? "Leave full screen" : "Full screen"}
          </Button>
          {downloadable ? (
            <Button
              size="sm"
              className="min-h-11"
              onClick={() => void download(source, `${documentName}.${extension}`)}
            >
              Download
            </Button>
          ) : null}
        </div>
      </div>

      {state === "loading" ? <Spinner label="Opening the document" /> : null}

      {state === "failed" ? (
        <Refusal
          title="This document cannot be shown here"
          reason={message ?? "The document could not be shown."}
          reasons={[
            "The document itself is unaffected, and nothing has been changed.",
            downloadable
              ? "Download it and open it in Word or Google Docs."
              : "Ask Legal for a copy to open in Word or Google Docs.",
          ]}
        />
      ) : null}

      {/* eslint-disable jsx-a11y/no-noninteractive-tabindex, jsx-a11y/no-noninteractive-element-interactions -- a scrollable document region must be reachable by keyboard and handles zoom shortcuts */}
      <section
        ref={mountRef}
        hidden={state === "failed"}
        tabIndex={0}
        onKeyDown={viewerKeys}
        style={{ height: fullscreen ? "calc(100vh - 5.5rem)" : height }}
        className="docx-viewer min-h-[22rem] overflow-auto rounded-lg border focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
        aria-label={`${documentName}, read only`}
      />
      {/* eslint-enable jsx-a11y/no-noninteractive-tabindex, jsx-a11y/no-noninteractive-element-interactions */}
    </div>
  );
}
