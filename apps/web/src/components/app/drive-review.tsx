"use client";

import { useRouter } from "next/navigation";
import * as React from "react";

import { Button, Card, CardBody, CardHeader, Field, Input, Notice, Refusal } from "@/components/ui";
import { api } from "@/lib/api";
import { driveLinkProblem } from "@/lib/drive";
import { useAction, useApi } from "@/lib/hooks";
import type { DocumentRecord, DriveStatus } from "@/lib/types";
import { formatDateTime } from "@/lib/utils";

function modifier(name: string | null, email: string | null): string | null {
  if (name && email && name.trim().toLowerCase() !== email.trim().toLowerCase()) {
    return `${name} (${email})`;
  }
  return name ?? email;
}

function DriveOpenLink({ url }: Readonly<{ url: string }>) {
  return (
    <a
      href={url}
      target="_blank"
      rel="noopener noreferrer"
      className="text-sm font-medium text-primary underline-offset-4 hover:underline"
    >
      Open in Google Drive
    </a>
  );
}

function FrozenRevision({ document }: Readonly<{ document: DocumentRecord }>) {
  if (!document.drive_version) return null;
  const by = modifier(document.drive_modified_by_name, document.drive_modified_by_email);
  return (
    <div className="text-xs text-muted-foreground">
      This version holds Drive revision {document.drive_version}
      {document.drive_modified_at ? `, last edited ${formatDateTime(document.drive_modified_at)}` : ""}
      {by ? ` by ${by}` : ""}.
    </div>
  );
}

type DriveStatusState = {
  data: DriveStatus | null | undefined;
  loading: boolean;
  error: unknown;
  reload?: () => void;
};

function LiveDriveState({
  document,
  status: provided,
}: Readonly<{ document: DocumentRecord; status?: DriveStatusState }>) {
  const own = useApi<DriveStatus>(
    provided || !document.drive_url ? null : `/documents/${document.id}/drive-status`,
    [document.drive_url],
  );
  const status: DriveStatusState = provided ?? own;
  if (!document.drive_url) return null;
  if (status.loading) {
    return <div className="text-xs text-muted-foreground">Checking the Drive file...</div>;
  }
  if (status.error) {
    return (
      <div className="flex flex-wrap items-center gap-2 text-xs text-destructive">
        <span>
          The Drive file could not be checked.{" "}
          {status.error instanceof Error ? status.error.message : "Try again in a minute."}
        </span>
        {status.reload ? (
          <Button size="sm" onClick={status.reload}>
            Retry
          </Button>
        ) : null}
      </div>
    );
  }
  if (!status.data) return null;
  const live = status.data;
  const by = modifier(live.modified_by_name, live.modified_by_email);
  return (
    <div className="space-y-2">
      <dl className="grid gap-x-4 gap-y-1 text-xs sm:grid-cols-3">
        <div>
          <dt className="text-muted-foreground">Last modified by</dt>
          <dd className="font-medium">{by ?? "Not reported by Drive"}</dd>
        </div>
        <div>
          <dt className="text-muted-foreground">Last modified</dt>
          <dd className="font-medium">
            {live.modified_at ? formatDateTime(live.modified_at) : "Not reported by Drive"}
          </dd>
        </div>
        <div>
          <dt className="text-muted-foreground">Drive revision</dt>
          <dd className="font-medium tabular-nums">
            {live.drive_version ?? "Unknown"}
            {live.frozen_version ? ` (this version holds ${live.frozen_version})` : ""}
          </dd>
        </div>
      </dl>
      {live.trashed ? (
        <Notice tone="warn" title="The Drive file is in the bin">
          Restore it in Google Drive before pulling.
        </Notice>
      ) : null}
      {live.newer_in_drive ? (
        <Notice tone="warn" title="Drive holds a newer revision">
          {live.frozen_version
            ? `Drive is at revision ${live.drive_version}; this version holds ${live.frozen_version}. `
            : `Drive is at revision ${live.drive_version} and nothing has been pulled yet. `}
          Pull latest to bring the changes in. Submitting for review pulls it first.
        </Notice>
      ) : null}
    </div>
  );
}

export function DriveReview({
  document,
  onChange,
  driveStatus,
}: Readonly<{
  document: DocumentRecord;
  onChange: () => void;
  driveStatus?: DriveStatusState;
}>) {
  if (document.drive_closed) {
    return (
      <Card>
        <CardHeader title="Google Drive" />
        <CardBody className="space-y-2">
          <p className="text-sm text-muted-foreground">{document.drive_closed}</p>
          {document.drive_url ? <DriveOpenLink url={document.drive_url} /> : null}
          <FrozenRevision document={document} />
        </CardBody>
      </Card>
    );
  }
  return <OpenDriveReview document={document} onChange={onChange} driveStatus={driveStatus} />;
}

function OpenDriveReview({
  document,
  onChange,
  driveStatus,
}: Readonly<{
  document: DocumentRecord;
  onChange: () => void;
  driveStatus?: DriveStatusState;
}>) {
  const router = useRouter();
  const [link, setLink] = React.useState(document.drive_url ?? "");
  const [linkError, setLinkError] = React.useState<string | null>(null);
  const [linkOpen, setLinkOpen] = React.useState(false);
  const firstLinkRender = React.useRef(true);
  const [notice, setNotice] = React.useState<string | null>(null);
  const inputId = React.useId();
  const focusLink = () => window.document.getElementById(inputId)?.focus();

  const saveLink = useAction(async (url: string) =>
    api<DocumentRecord>(`/documents/${document.id}/drive-link`, { method: "PUT", body: { url } }),
  );

  const pull = useAction(async () =>
    api<DocumentRecord>(`/documents/${document.id}/drive-pull`, { method: "POST" }),
  );

  const push = useAction(async () =>
    api<DocumentRecord>(`/documents/${document.id}/drive-push`, { method: "POST" }),
  );

  const sendToDrive = async () => {
    setNotice(null);
    const sent = await push.run();
    if (!sent) return;
    setLink(sent.drive_url ?? "");
    setNotice("Sent to Google Drive as a Google Doc in the matter's folder.");
    onChange();
  };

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
    setLink(saved.drive_url ?? link.trim());
    setLinkOpen(false);
    setNotice("Drive link saved.");
    onChange();
  };

  const serverLinkError = saveLink.error?.fieldErrors.url ?? null;
  React.useEffect(() => {
    if (serverLinkError) window.document.getElementById(inputId)?.focus();
  }, [serverLinkError, inputId]);

  const pullLatest = async () => {
    setNotice(null);
    const pulled = await pull.run();
    if (!pulled) return;
    if (pulled.id === document.id) {
      setNotice("The Drive file has not changed since this version. Nothing new was saved.");
      onChange();
      return;
    }
    router.push(`/workspace/documents/${pulled.id}`);
  };

  const saved = Boolean(document.drive_url);
  const linkChanged = link.trim() !== (document.drive_url ?? "");
  const showLinkForm = !saved || linkOpen || Boolean(serverLinkError) || Boolean(linkError);

  React.useEffect(() => {
    setLink(document.drive_url ?? "");
  }, [document.drive_url]);

  const toggleLink = () => {
    if (!showLinkForm) {
      setLinkOpen(true);
      return;
    }
    setLink(document.drive_url ?? "");
    setLinkError(null);
    saveLink.clearError();
    setLinkOpen(false);
  };

  React.useEffect(() => {
    if (firstLinkRender.current) {
      firstLinkRender.current = false;
      return;
    }
    if (showLinkForm) window.document.getElementById(inputId)?.focus();
  }, [showLinkForm, inputId]);

  return (
    <Card>
      <CardHeader
        title="Review in Google Drive"
        subtitle="Edits are made only in Google Drive. Send the draft to the legal Shared Drive, edit it in Google Docs, and pull it back when review is done."
      />
      <CardBody className="space-y-3">
        {saved ? null : (
          <div className="space-y-2 border-b pb-3">
            <div className="flex flex-wrap items-center gap-2">
              <Button
                disabled={push.busy}
                loading={push.busy}
                onClick={() => void sendToDrive()}
              >
                Send to Google Drive
              </Button>
              <span className="text-xs text-muted-foreground">
                Uploads this version as a Google Doc into the matter&apos;s folder.
              </span>
            </div>
            {push.error ? (
              <Refusal title="The upload was refused" reason={push.error.message} />
            ) : null}
          </div>
        )}
        {saved ? (
          <div className="flex flex-wrap items-center gap-2">
            {!showLinkForm ? <DriveOpenLink url={document.drive_url!} /> : null}
            <Button aria-expanded={showLinkForm} onClick={toggleLink}>
              {showLinkForm ? "Keep the current link" : "Change the link"}
            </Button>
          </div>
        ) : null}
        {showLinkForm ? (
        <form noValidate onSubmit={submitLink} className="space-y-3">
          <Field
            label="Drive link"
            hint="Only if you uploaded the file yourself. It must be in a Shared Drive the platform's service account belongs to."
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
            {saved ? <DriveOpenLink url={document.drive_url!} /> : null}
            {saveLink.error && !serverLinkError ? (
              <span className="text-xs text-destructive">{saveLink.error.message}</span>
            ) : null}
          </div>
        </form>
        ) : null}

        <div className="flex flex-wrap items-center gap-2 border-t pt-3">
          <Button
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

        <LiveDriveState
          key={`${document.id}-${document.drive_url}`}
          document={document}
          status={driveStatus}
        />
        <FrozenRevision document={document} />
        {pull.error ? (
          <div className="space-y-2">
            <Refusal
              title="The pull was refused"
              reason={pull.error.message}
              reasons={Object.values(pull.error.fieldErrors ?? {})}
            />
            <Button disabled={pull.busy} loading={pull.busy} onClick={() => void pullLatest()}>
              Retry
            </Button>
          </div>
        ) : null}
        {notice ? <Notice tone="info" title="Google Drive">{notice}</Notice> : null}
      </CardBody>
    </Card>
  );
}
