"use client";

import * as React from "react";

import { Button, Field, Input } from "@/components/ui";
import { api } from "@/lib/api";
import { driveLinkProblem } from "@/lib/drive";
import { useAction } from "@/lib/hooks";
import type { DocumentRecord } from "@/lib/types";

export function DrivePaperField({
  matterId,
  label = "Or fetch it from Google Drive",
  onDone,
}: Readonly<{ matterId: string; label?: string; onDone: () => void }>) {
  const [link, setLink] = React.useState("");
  const [linkError, setLinkError] = React.useState<string | null>(null);
  const inputId = React.useId();
  const focusLink = () => window.document.getElementById(inputId)?.focus();

  const fetchPaper = useAction(async (url: string) =>
    api<DocumentRecord>(`/matters/${matterId}/paper/from-drive`, { method: "POST", body: { url } }),
  );

  const serverError = fetchPaper.error?.fieldErrors.url ?? fetchPaper.error?.fieldErrors.file ?? null;
  React.useEffect(() => {
    if (serverError) focusLink();
  }, [serverError]);

  const submit = async () => {
    const problem = driveLinkProblem(link);
    setLinkError(problem);
    if (problem) {
      focusLink();
      return;
    }
    if ((await fetchPaper.run(link.trim())) === null) return;
    setLink("");
    onDone();
  };

  return (
    <Field
      label={label}
      hint="A Google Doc or Word file in a Shared Drive the platform's service account belongs to. It is read once, as it stands now."
      error={linkError ?? serverError}
    >
      <div className="space-y-2">
        <div className="flex flex-wrap items-center gap-2">
          <Input
            id={inputId}
            type="url"
            inputMode="url"
            maxLength={2048}
            className="min-w-0 flex-1"
            value={link}
            aria-invalid={Boolean(linkError ?? serverError)}
            placeholder="https://docs.google.com/document/d/..."
            onChange={(event) => {
              setLink(event.target.value);
              if (linkError) setLinkError(null);
            }}
            onKeyDown={(event) => {
              if (event.key === "Enter") {
                event.preventDefault();
                void submit();
              }
            }}
          />
          <Button type="button" loading={fetchPaper.busy} disabled={fetchPaper.busy} onClick={() => void submit()}>
            {fetchPaper.busy ? "Fetching" : "Fetch from Drive"}
          </Button>
        </div>
        {fetchPaper.error && !serverError ? (
          <p className="text-sm text-destructive">{fetchPaper.error.message}</p>
        ) : null}
      </div>
    </Field>
  );
}
