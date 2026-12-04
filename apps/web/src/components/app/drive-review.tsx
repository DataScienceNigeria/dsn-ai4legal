"use client";

import { useRouter } from "next/navigation";
import * as React from "react";

import { Button, Card, CardBody, CardHeader, Field, Input, Notice, Refusal } from "@/components/ui";
import { api } from "@/lib/api";
import { driveLinkProblem } from "@/lib/drive";
import { useAction } from "@/lib/hooks";
import type { DocumentRecord } from "@/lib/types";
import { formatDateTime } from "@/lib/utils";

export function DriveReview({
  document,
  onChange,
}: Readonly<{ document: DocumentRecord; onChange: () => void }>) {
  const router = useRouter();
  const [link, setLink] = React.useState(document.drive_url ?? "");
  const [linkError, setLinkError] = React.useState<string | null>(null);
  const [notice, setNotice] = React.useState<string | null>(null);
  const inputId = React.useId();
  const focusLink = () => window.document.getElementById(inputId)?.focus();

  const saveLink = useAction(async (url: string) =>
    api<DocumentRecord>(`/documents/${document.id}/drive-link`, { method: "PUT", body: { url } }),
  );

  const pull = useAction(async () =>
    api<DocumentRecord>(`/documents/${document.id}/drive-pull`, { method: "POST" }),
  );

  const submitLink = async (event: React.FormEvent) => {
    event.preventDefault();
    setNotice(null);
    const problem = driveLinkProblem(link);
    setLinkError(problem);
    if (problem) {
      focusLink();
      return;
    }
    const saved = await saveLink.run(link.trim());
    if (!saved) return;
    setNotice("Drive link saved.");
    onChange();
  };

  const serverLinkError = saveLink.error?.fieldErrors.url ?? null;
  React.useEffect(() => {
    if (serverLinkError) focusLink();
  }, [serverLinkError]);

  const pullLatest = async () => {
    setNotice(null);
    const pulled = await pull.run();
    if (!pulled) return;
    if (pulled.id === document.id) {
      setNotice("The Drive file has not changed since this version. Nothing new was saved.");
      return;
    }
    router.push(`/workspace/documents/${pulled.id}`);
  };

  const saved = Boolean(document.drive_url);
  const linkChanged = link.trim() !== (document.drive_url ?? "");

  return (
    <Card>
      <CardHeader
        title="Review in Google Drive"
        subtitle="Upload the generated file to the legal Shared Drive, save its link here, and pull it back when review is done."
      />
      <CardBody className="space-y-3">
        <form noValidate onSubmit={submitLink} className="space-y-3">
          <Field
            label="Drive link"
            hint="The file must be in a Shared Drive the platform's service account belongs to."
            error={linkError ?? serverLinkError}
            required
          >
            <Input
              id={inputId}
              type="url"
              inputMode="url"
              maxLength={2048}
              value={link}
              aria-invalid={Boolean(linkError ?? serverLinkError)}
              placeholder="https://docs.google.com/document/d/..."
              onChange={(event) => {
                setLink(event.target.value);
                if (linkError) setLinkError(null);
              }}
            />
          </Field>
          <div className="flex flex-wrap items-center gap-2">
            <Button type="submit" disabled={saveLink.busy || !linkChanged} loading={saveLink.busy}>
              {saved ? "Update the link" : "Save the link"}
            </Button>
            {saved ? (
              <a
                href={document.drive_url!}
                target="_blank"
                rel="noopener noreferrer"
                className="text-sm font-medium text-primary underline-offset-4 hover:underline"
              >
                Open in Google Drive
              </a>
            ) : null}
            {saveLink.error && !serverLinkError ? (
              <span className="text-xs text-destructive">{saveLink.error.message}</span>
            ) : null}
          </div>
        </form>

        <div className="flex flex-wrap items-center gap-2 border-t pt-3">
          <Button
            variant="primary"
            disabled={!saved || linkChanged || pull.busy}
            loading={pull.busy}
            onClick={() => void pullLatest()}
          >
            Pull latest from Drive
          </Button>
          <span className="text-xs text-muted-foreground">
            {saved
              ? linkChanged
                ? "Save the new link before pulling."
                : "Saves the Drive file as the next version. That version is what goes to approval and signing."
              : "Save a Drive link first."}
          </span>
        </div>

        {document.drive_version ? (
          <div className="text-xs text-muted-foreground">
            This version was pulled from Drive revision {document.drive_version}
            {document.drive_modified_at ? `, last edited ${formatDateTime(document.drive_modified_at)}` : ""}.
          </div>
        ) : null}
        {pull.error ? <Refusal title="The pull was refused" reason={pull.error.message} /> : null}
        {notice ? <Notice tone="info" title="Google Drive">{notice}</Notice> : null}
      </CardBody>
    </Card>
  );
}
