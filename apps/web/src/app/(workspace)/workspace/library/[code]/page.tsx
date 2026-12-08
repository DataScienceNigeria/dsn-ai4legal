"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import * as React from "react";

import { Icon } from "@/components/app/icons";
import {
  CandidateReview,
  PlaybookView,
  ProposeVersion,
  TemplateVersionList,
  VersionDecision,
} from "@/components/app/library-actions";
import { OpenProposalCard, useOpenDraft } from "@/components/app/open-proposal";
import { RecordClassBadge } from "@/components/app/record-class-badge";
import { RetireItem } from "@/components/app/retire-item";
import { useRoles } from "@/components/app/session";
import { WordViewer } from "@/components/app/word-viewer";
import {
  Button,
  Card,
  CardBody,
  Empty,
  MenuItem,
  Mono,
  More,
  Notice,
  PageTitle,
  Pill,
  Spinner,
} from "@/components/ui";
import { download } from "@/lib/api";
import { useApi, useQueryParams, useRouteParams } from "@/lib/hooks";
import type { Template, TemplateVersion } from "@/lib/types";
import { formatDate, titleCase } from "@/lib/utils";

/*
  A template is read and edited on its own page rather than in a dialog. A
  dialog gives a document a few hundred pixels between two scrollbars, which is
  no way to read an agreement, and it puts the reader one stray click from
  losing their place.
*/
function TemplateHeader({
  template,
  version,
  code,
  viewingDraft,
  draft,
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
  viewingDraft: boolean;
  draft: TemplateVersion | undefined;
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
          {viewingDraft ? (
            <Pill tone="warn">Reading the draft</Pill>
          ) : (
            <Pill tone={template.current ? "good" : "warn"}>
              {template.current
                ? `${titleCase(template.current.status)}, in use`
                : "Draft only, nothing generates yet"}
            </Pill>
          )}
          <span>{titleCase(template.agreement_type)}</span>
          <span>{template.jurisdiction}</span>
          <RecordClassBadge value={template.record_class} />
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
          {draft && template.current ? (
            <Button size="sm" variant={viewingDraft ? "dark" : "primary"} onClick={onToggleMode}>
              <Icon name="templates" className="h-4 w-4" />
              {viewingDraft ? "Read the version in force" : "Read the draft"}
            </Button>
          ) : null}
          {/* A draft is only worth writing if it can be put into force from
              here. Publishing needs the legal lead and a fresh sign-in;
              the control renders nothing for anyone else. */}
          {draft ? (
            <VersionDecision
                  reference={draft.reference}
                  status={draft.status}
                  proposedById={draft.proposed_by_id}
                  onDone={onChanged}
                />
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

export default function TemplatePage() {
  const { code } = useRouteParams<{ code: string }>();
  const router = useRouter();
  const params = useQueryParams();
  const { has } = useRoles();

  const template = useApi<Template>(`/templates/${code}`, [code]);
  const data = template.data;
  const draft = (data?.versions ?? []).find((version) => version.status === "draft");
  const mayEdit = has("counsel", "head_of_legal");

  const viewingDraft =
    Boolean(draft) && (params.get("mode") === "draft" || (Boolean(data) && !data?.current));
  const [extracting, setExtracting] = React.useState(false);
  const [replacing, setReplacing] = React.useState(false);
  const openDraft = useOpenDraft("template", code, Boolean(draft) && mayEdit);
  const [sourceKind, setSourceKind] = React.useState<string | null>(null);

  React.useEffect(() => {
    setSourceKind(null);
  }, [viewingDraft]);

  function setMode(mode: "current" | "draft") {
    router.replace(mode === "draft" ? `/workspace/library/${code}?mode=draft` : `/workspace/library/${code}`);
  }

  if (template.loading) return <Spinner label="Opening the template" />;
  if (template.error || !data) {
    return <Empty title="That template was not found" detail={template.error?.message} />;
  }

  const version = viewingDraft ? draft : (data.current ?? draft);

  return (
    <div className="space-y-3">
      <TemplateHeader
        template={data}
        version={version}
        code={code}
        viewingDraft={viewingDraft}
        draft={draft}
        onToggleMode={() => setMode(viewingDraft ? "current" : "draft")}
        canPropose={mayEdit}
        canExtract={Boolean(draft?.import_id) && has("head_of_legal")}
        onExtract={() => setExtracting(true)}
        onChanged={() => template.reload()}
        onRetired={(message) =>
          router.push(`/workspace/library?tab=templates&retired=${encodeURIComponent(message)}`)
        }
      />

      <TemplateVersionList template={data} onChanged={() => template.reload()} />

      {extracting && draft?.import_id ? (
        <CandidateReview
          importId={draft.import_id}
          onDone={() => template.reload()}
          onClose={() => setExtracting(false)}
        />
      ) : null}

      {draft && mayEdit && openDraft.draft ? (
        <OpenProposalCard
          draft={openDraft.draft}
          onChanged={() => {
            openDraft.reload();
            template.reload();
          }}
          onReplace={() => setReplacing(true)}
        />
      ) : null}
      {replacing && openDraft.draft ? (
        <ProposeVersion
          kind="template"
          code={code}
          current={null}
          replace={openDraft.draft.reference}
          onClosed={() => setReplacing(false)}
          onDone={() => {
            openDraft.reload();
            template.reload();
          }}
        />
      ) : null}

      {sourceKind === "rebuilt" ? (
        <Notice tone="warn" title="The original file could not be fetched">
          This version is rebuilt from the saved text and may differ from the original Word
          document, in formatting, tables and headers especially. The missing file has been
          logged as a storage incident.
        </Notice>
      ) : null}

      <Card className="overflow-hidden">
        <CardBody className="p-0">
          <WordViewer
            key={viewingDraft ? "draft" : "current"}
            source={
              viewingDraft
                ? `/templates/${code}/preview?version=${draft?.reference ?? ""}`
                : `/templates/${code}/preview`
            }
            documentName={data.name}
            downloadable={false}
            onSource={setSourceKind}
            height="min(calc(100vh - 15rem), 80vh)"
          />
        </CardBody>
      </Card>
    </div>
  );
}
