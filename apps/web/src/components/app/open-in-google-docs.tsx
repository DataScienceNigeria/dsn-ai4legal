"use client";

import Link from "next/link";
import * as React from "react";

import { Button, Modal, Refusal } from "@/components/ui";
import { api } from "@/lib/api";
import { useAction } from "@/lib/hooks";
import type { DocumentRecord } from "@/lib/types";

const PRIMARY_LINK =
  "inline-flex h-9 items-center justify-center whitespace-nowrap rounded-md border border-brand bg-brand px-3.5 text-sm font-medium text-brand-foreground no-underline transition-colors hover:brightness-110 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-offset-1 focus-visible:ring-offset-background";

function GoogleDocLink({
  url,
  children,
  onClick,
}: Readonly<{ url: string; children: React.ReactNode; onClick?: () => void }>) {
  return (
    <a href={url} target="_blank" rel="noopener noreferrer" className={PRIMARY_LINK} onClick={onClick}>
      {children}
    </a>
  );
}

export function OpenInGoogleDocs({
  document,
  canSend,
  onChange,
}: Readonly<{ document: DocumentRecord; canSend: boolean; onChange: () => void }>) {
  const [asking, setAsking] = React.useState(false);
  const [sentUrl, setSentUrl] = React.useState<string | null>(null);
  const latest = document.latest;

  const push = useAction(async (id: string) =>
    api<DocumentRecord>(`/documents/${id}/drive-push`, { method: "POST" }),
  );

  if (!latest || (latest.signed && latest.id === document.id)) return null;
  if (latest.drive_url && !latest.signed) {
    return <GoogleDocLink url={latest.drive_url}>View the document</GoogleDocLink>;
  }

  const close = () => {
    if (push.busy) return;
    setAsking(false);
    if (sentUrl || push.error) onChange();
  };

  const send = async () => {
    const sent = await push.run(latest.id);
    if (!sent?.drive_url) return;
    const tab = globalThis.open(sent.drive_url, "_blank");
    if (!tab) {
      setSentUrl(sent.drive_url);
      return;
    }
    tab.opener = null;
    setAsking(false);
    onChange();
  };

  const sendable = canSend && !latest.signed && !latest.ai_proposed;

  let title = "This document is not on Google Drive yet";
  let detail = `Version ${latest.version} has not been sent to Google Drive. Ask Legal to send it.`;
  if (sentUrl) {
    title = "Sent to Google Drive";
    detail = "Your browser blocked the new tab. Open the document with the button below.";
  } else if (latest.signed) {
    title = "The latest version is the signed copy";
    detail = `Version ${latest.version} is signed. Signed copies are not kept in Google Docs. Open its page to download it.`;
  } else if (latest.ai_proposed) {
    detail = `Version ${latest.version} is an AI draft that has not been accepted yet. Legal must accept it on the matter before it can be sent to Google Drive.`;
  } else if (sendable) {
    detail = `Version ${latest.version} will be added to the matter's folder in the legal Shared Drive as a Google Doc, then opened in a new tab. Send it now?`;
  }

  return (
    <>
      <Button variant="primary" onClick={() => setAsking(true)}>
        View the document
      </Button>
      <Modal
        open={asking}
        title={title}
        subtitle={detail}
        width="sm"
        dismissible={!push.busy}
        onClose={close}
        footer={
          <>
            <Button onClick={close} disabled={push.busy}>
              {sendable && !sentUrl ? "Not now" : "Close"}
            </Button>
            {sentUrl ? (
              <GoogleDocLink url={sentUrl} onClick={close}>
                Open in Google Docs
              </GoogleDocLink>
            ) : null}
            {latest.signed ? (
              <Link href={`/workspace/documents/${latest.id}`} className={PRIMARY_LINK}>
                Go to the signed copy
              </Link>
            ) : null}
            {sendable && !sentUrl ? (
              <Button variant="primary" loading={push.busy} onClick={() => void send()}>
                {push.busy ? "Sending" : push.error ? "Try again" : "Send and open"}
              </Button>
            ) : null}
          </>
        }
      >
        {push.error ? (
          <Refusal title="The document was not sent" reason={push.error.message} />
        ) : null}
      </Modal>
    </>
  );
}
