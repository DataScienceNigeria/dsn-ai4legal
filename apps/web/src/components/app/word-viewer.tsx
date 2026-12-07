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
  const mountRef = React.useRef<HTMLDivElement>(null);
  const [state, setState] = React.useState<"loading" | "ready" | "failed">("loading");
  const [message, setMessage] = React.useState<string | null>(null);
  const [fullscreen, setFullscreen] = React.useState(false);
  const [extension, setExtension] = React.useState("docx");
  const sourceRef = React.useRef(onSource);
  sourceRef.current = onSource;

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
      <div className="flex flex-wrap items-center justify-end gap-2">
        <Button
          size="sm"
          onClick={() => setFullscreen((previous) => !previous)}
          title={fullscreen ? "Leave full screen, or press escape" : "Use the whole window"}
        >
          {fullscreen ? "Leave full screen" : "Full screen"}
        </Button>
        {downloadable ? (
          <Button size="sm" onClick={() => void download(source, `${documentName}.${extension}`)}>
            Download
          </Button>
        ) : null}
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

      <div
        ref={mountRef}
        hidden={state === "failed"}
        style={{ height: fullscreen ? "calc(100vh - 5.5rem)" : height }}
        className="docx-viewer min-h-[22rem] overflow-auto rounded-lg border"
        aria-label={`${documentName}, read only`}
      />
    </div>
  );
}
