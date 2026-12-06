"use client";

import Link from "next/link";
import { useParams, useRouter } from "next/navigation";
import * as React from "react";

import { Icon } from "@/components/app/icons";
import {
  CandidateReview,
  PlaybookView,
  ProposeVersion,
  VersionDecision,
} from "@/components/app/library-actions";
import { RetireItem } from "@/components/app/retire-item";
import { useRoles, useSession } from "@/components/app/session";
import { SuperDocEditor } from "@/components/app/superdoc-editor";
import {
  Button,
  Card,
  CardBody,
  Confirm,
  Empty,
  Field,
  MenuItem,
  Modal,
  Mono,
  More,
  Notice,
  PageTitle,
  Pill,
  Refusal,
  Spinner,
  Textarea,
} from "@/components/ui";
import { api, download, upload } from "@/lib/api";
import { useAction, useApi, useQueryParams } from "@/lib/hooks";
import type { Template, TemplateVersion } from "@/lib/types";
import { cn, formatDate, titleCase } from "@/lib/utils";

const DOCX = "application/vnd.openxmlformats-officedocument.wordprocessingml.document";

/*
  A template is read and edited on its own page rather than in a dialog. A
  dialog gives a document a few hundred pixels between two scrollbars, which is
  no way to read an agreement, and it puts the reader one stray click from
  losing their place.
*/
/*
  An approved version is never edited in place, so editing needs a draft. Where
  there is none this makes one from the version in force, rather than greying
  the button out and leaving the reader to discover that "propose a change" was
  the way in. The reason is still demanded and the draft still has to be
  published, so nothing is skipped.
*/
function editLabel(editing: boolean, hasDraft: boolean): string {
  if (editing) return "Done editing";
  return hasDraft ? "Edit the draft" : "Edit, as a new draft";
}

function TemplateHeader({
  template,
  version,
  code,
  editing,
  draft,
  mayEdit,
  canPropose,
  canExtract,
  onToggleMode,
  onExtract,
  onChanged,
  onRetired,
}: Readonly<{
  template: Template;
  version: TemplateVersion | undefined;
  code: string;
  editing: boolean;
  draft: TemplateVersion | undefined;
  mayEdit: boolean;
  canPropose: boolean;
  canExtract: boolean;
  onToggleMode: () => void;
  onExtract: () => void;
  onChanged: () => void;
  onRetired: (message: string) => void;
}>) {
  return (
    <PageTitle
      title={template.name}
      subtitle={
        <span className="flex flex-wrap items-center gap-x-3 gap-y-1.5">
          <Mono className="whitespace-nowrap">{version?.reference ?? "No version"}</Mono>
          {editing ? (
            <Pill tone="warn">Editing the draft, saved as you type</Pill>
          ) : (
            <Pill tone={template.current ? "good" : "warn"}>
              {template.current
                ? `${titleCase(template.current.status)}, in use`
                : "Draft only, nothing generates yet"}
            </Pill>
          )}
          <span>{titleCase(template.agreement_type)}</span>
          <span>{template.jurisdiction}</span>
          {template.current?.effective_date ? (
            <span>Effective {formatDate(template.current.effective_date)}</span>
          ) : null}
        </span>
      }
      /*
        One next step, filled, and everything else behind More. Seven buttons of
        equal weight was the same as none: nothing among them said which one you
        opened the page to press. The next step here is the draft, or publishing
        it once one exists, so those two are the only ones that stay out.
      */
      actions={
        <>
          <Button
            size="sm"
            variant={editing ? "dark" : "primary"}
            disabled={!mayEdit}
            onClick={onToggleMode}
            title={mayEdit ? undefined : "Editing a template needs legal staff or the legal lead."}
          >
            <Icon name={editing ? "templates" : "rename"} className="h-4 w-4" />
            {editLabel(editing, Boolean(draft))}
          </Button>
          {/* A draft is only worth writing if it can be put into force from
              here. Publishing needs the legal lead and a fresh sign-in;
              the control renders nothing for anyone else. */}
          {draft ? (
            <VersionDecision reference={draft.reference} status={draft.status} onDone={onChanged} />
          ) : null}
          <More>
            <MenuItem href="/workspace/library">Back to the library</MenuItem>
            <PlaybookView agreementType={template.agreement_type} />
            <MenuItem onClick={() => void download(`/templates/${code}/preview`, `${code}.docx`)}>
              Save as .docx
            </MenuItem>
            {canExtract ? <MenuItem onClick={onExtract}>Extract clauses</MenuItem> : null}
            {canPropose ? (
              <ProposeVersion
                kind="template"
                code={code}
                current={null}
                onDone={onChanged}
                variant="default"
              />
            ) : null}
          </More>
          <RetireItem kind="template" id={template.id} label={`${template.code}, ${template.name}`} onDone={onRetired} />
        </>
      }
    />
  );
}

function StartDraftDialog({
  open,
  inForce,
  reason,
  busy,
  error,
  onReason,
  onCancel,
  onConfirm,
}: Readonly<{
  open: boolean;
  inForce: string | null;
  reason: string;
  busy: boolean;
  error: string | null;
  onReason: (value: string) => void;
  onCancel: () => void;
  onConfirm: () => void;
}>) {
  return (
    <Modal
      open={open}
      title="Edit as a new draft"
      subtitle={`${inForce ?? "The version in force"} is approved, and an approved version is what documents were generated from. Editing starts a new draft from it, which supersedes it only once published.`}
      width="sm"
      onClose={onCancel}
      footer={
        <>
          <Button onClick={onCancel}>Cancel</Button>
          <Button variant="primary" disabled={!reason.trim() || busy} onClick={onConfirm}>
            {busy ? "Creating the draft" : "Create it and edit"}
          </Button>
        </>
      }
    >
      {error ? <Refusal title="That draft was not created" reason={error} /> : null}
      <Field label="What are you changing, and why" required>
        <Textarea value={reason} onChange={(event) => onReason(event.target.value)} />
      </Field>
    </Modal>
  );
}

export default function TemplatePage() {
  const { code } = useParams<{ code: string }>();
  const router = useRouter();
  const params = useQueryParams();
  const { me } = useSession();
  const { has } = useRoles();

  const template = useApi<Template>(`/templates/${code}`, [code]);
  const data = template.data;
  const draft = (data?.versions ?? []).find((version) => version.status === "draft");
  const mayEdit = has("counsel", "head_of_legal", "admin");

  const editing = params.get("mode") === "edit" && mayEdit && Boolean(draft);
  const [extracting, setExtracting] = React.useState(false);
  const [opening, setOpening] = React.useState(false);
  const [reason, setReason] = React.useState("");
  const [sourceKind, setSourceKind] = React.useState<string | null>(null);
  const [confirmingRebuild, setConfirmingRebuild] = React.useState(false);
  const [generation, setGeneration] = React.useState(0);

  React.useEffect(() => {
    setSourceKind(null);
  }, [editing]);

  /*
    The original file of the draft is gone. Editing the rebuilt copy would
    autosave it over the paper, so it is a separate, confirmed step that the
    API records, and the editor only opens once the rebuilt file is the draft.
  */
  const rebuild = useAction(async () => {
    await api(`/templates/${code}/source/rebuild`, { method: "POST" });
    setConfirmingRebuild(false);
    setSourceKind(null);
    setGeneration((value) => value + 1);
    template.reload();
  });

  /*
    An approved version is never edited in place, so editing needs a draft.
    Rather than greying the button out and leaving the reader to discover that
    "Propose a change" is the way in, the button opens the draft when there is
    one and creates it when there is not. The reason is still demanded, and the
    new draft still has to be published, so nothing is skipped.
  */
  const startDraft = useAction(async () => {
    await api(`/templates/${code}/versions`, {
      method: "POST",
      body: { change_summary: reason.trim() },
    });
    template.reload();
    setOpening(false);
    setReason("");
    router.replace(`/workspace/library/${code}?mode=edit`);
  });

  const save = React.useCallback(
    async (blob: Blob) => {
      await upload(
        `/templates/${code}/source`,
        new File([blob], `${code}.docx`, { type: DOCX }),
        "PUT",
      );
    },
    [code],
  );

  function setMode(mode: "read" | "edit") {
    router.replace(mode === "edit" ? `/workspace/library/${code}?mode=edit` : `/workspace/library/${code}`);
  }

  if (template.loading) return <Spinner label="Opening the template" />;
  if (template.error || !data) {
    return <Empty title="That template was not found" detail={template.error?.message} />;
  }

  const version = editing ? draft : (data.current ?? draft);

  return (
    <div className="space-y-3">
      <TemplateHeader
        template={data}
        version={version}
        code={code}
        editing={editing}
        draft={draft}
        mayEdit={mayEdit}
        onToggleMode={() => {
          if (editing) setMode("read");
          else if (draft) setMode("edit");
          else setOpening(true);
        }}
        canPropose={mayEdit}
        canExtract={Boolean(draft?.import_id) && has("head_of_legal", "admin")}
        onExtract={() => setExtracting(true)}
        onChanged={() => template.reload()}
        onRetired={(message) =>
          router.push(`/workspace/library?tab=templates&retired=${encodeURIComponent(message)}`)
        }
      />

      <StartDraftDialog
        open={opening}
        inForce={data.current?.reference ?? null}
        reason={reason}
        busy={startDraft.busy}
        error={startDraft.error?.message ?? null}
        onReason={setReason}
        onCancel={() => setOpening(false)}
        onConfirm={() => void startDraft.run()}
      />

      {extracting && draft?.import_id ? (
        <CandidateReview
          importId={draft.import_id}
          onDone={() => template.reload()}
          onClose={() => setExtracting(false)}
        />
      ) : null}

      {sourceKind === "rebuilt" && !editing ? (
        <Notice tone="warn" title="The original file could not be fetched">
          This version is rebuilt from the saved text and may differ from the original Word
          document, in formatting, tables and headers especially. The missing file has been
          logged as a storage incident.
        </Notice>
      ) : null}

      {sourceKind === "rebuilt" && editing ? (
        <Notice tone="bad" title="The original file of this draft is missing">
          <p>
            Editing here would save over it with a copy rebuilt from the saved text, which may
            differ from the original. You can start from the rebuilt version instead; that
            replaces the missing file and is recorded on the audit trail.
          </p>
          <div className="mt-3 flex flex-wrap gap-2">
            <Button size="sm" variant="primary" onClick={() => setConfirmingRebuild(true)}>
              Start editing from the rebuilt version
            </Button>
            <Button size="sm" onClick={() => setMode("read")}>
              Back to reading
            </Button>
          </div>
        </Notice>
      ) : null}

      <Confirm
        open={confirmingRebuild}
        title="Start from the rebuilt version?"
        detail="The draft's missing file is replaced with a copy rebuilt from the saved text. Formatting the rebuild could not carry over is not recovered. This is recorded on the audit trail."
        confirmLabel="Replace and start editing"
        destructive
        busy={rebuild.busy}
        error={rebuild.error?.message ?? null}
        onCancel={() => setConfirmingRebuild(false)}
        onConfirm={() => void rebuild.run()}
      />

      <Card className={cn("overflow-hidden", editing && sourceKind === "rebuilt" && "hidden")}>
        <CardBody className="p-0">
          <SuperDocEditor
            key={`${editing ? "edit" : "read"}-${generation}`}
            source={
              editing
                ? `/templates/${code}/preview?version=${draft?.reference ?? ""}`
                : `/templates/${code}/preview`
            }
            documentName={data.name}
            mode={editing ? "editing" : "viewing"}
            exportable={false}
            onAutosave={editing ? save : undefined}
            onSource={setSourceKind}
            refuseRebuilt={editing}
            user={{ name: me?.name ?? "Legal", email: me?.email ?? "" }}
            height="min(calc(100vh - 15rem), 80vh)"
          />
        </CardBody>
      </Card>
    </div>
  );
}
