import type { DocumentReviewState } from "@/components/app/document-review";
import type { Check, DocumentIntegrity, DriveStatus } from "@/lib/types";
import { titleCase } from "@/lib/utils";

export type DocumentTaskActionKind = "run_review" | "pull_drive" | "open_checks" | "open_changes";

export type DocumentTask = {
  id: string;
  title: string;
  detail?: string;
  tone: "bad" | "warn" | "neutral";
  actionLabel?: string;
  actionKind?: DocumentTaskActionKind;
  href?: string;
  hrefLabel?: string;
};

export type DocumentTaskInput = {
  integrityStatus?: DocumentIntegrity["status"] | null;
  integrityDetail?: string | null;
  aiProposed?: boolean;
  matterId?: string | null;
  partyDetailsChanged?: boolean;
  isLegal: boolean;
  driveStatus?: DriveStatus | null;
  driveLoading?: boolean;
  reviewState?: DocumentReviewState | null;
  reviewLoading?: boolean;
  consistencyChecks: readonly Check[];
};

export function buildDocumentTasks(input: Readonly<DocumentTaskInput>): DocumentTask[] {
  const tasks: DocumentTask[] = [];

  if (input.integrityStatus === "changed") {
    tasks.push({
      id: "integrity",
      title: "This document could not be verified",
      detail: input.integrityDetail
        ? `${input.integrityDetail} Do not rely on it until Legal has checked it. The check has been recorded.`
        : "Do not rely on it until Legal has checked it. The check has been recorded.",
      tone: "bad",
    });
  }

  if (input.isLegal) {
    if (input.aiProposed) {
      tasks.push({
        id: "ai-draft",
        title: "This AI draft has not been accepted yet",
        detail: "Legal accepts it on the matter.",
        tone: "warn",
        href: input.matterId ? `/workspace/matters/${input.matterId}` : undefined,
        hrefLabel: input.matterId ? "Open the matter" : undefined,
      });
    }

    if (input.partyDetailsChanged) {
      tasks.push({
        id: "party-details",
        title: "Party details changed in the register",
        tone: "warn",
        actionLabel: "See the party details",
        actionKind: "open_checks",
      });
    }

    if (!input.aiProposed && !input.driveLoading && input.driveStatus?.trashed) {
      tasks.push({
        id: "drive-trashed",
        title: "The Drive file is in the bin. Restore it in Google Drive before pulling.",
        tone: "warn",
      });
    } else if (!input.aiProposed && !input.driveLoading && input.driveStatus?.newer_in_drive) {
      tasks.push({
        id: "drive-newer",
        title: "Google Drive has newer changes",
        detail: "Pulling them in makes a new version, so do this before the review.",
        tone: "warn",
        actionLabel: "Pull latest",
        actionKind: "pull_drive",
      });
    }

    if (!input.reviewLoading && input.reviewState?.generated) {
      const state = input.reviewState;
      const open = state.findings.filter((finding) => finding.status === "open").length;
      if (!state.review) {
        tasks.push({
          id: "review-not-run",
          title: "The document review has not run",
          tone: "warn",
          actionLabel: "Run the review",
          actionKind: "run_review",
        });
      } else if (state.stale) {
        tasks.push({
          id: "review-stale",
          title: "The document changed since the last review",
          tone: "warn",
          actionLabel: "Run the review again",
          actionKind: "run_review",
        });
      } else if (state.review.agent_outcome !== "ok" && !state.review.override_reason) {
        tasks.push({
          id: "review-failed",
          title: "The document review could not run",
          tone: "warn",
          actionLabel: "See the review",
          actionKind: "open_checks",
        });
      } else if (open > 0) {
        tasks.push({
          id: "review-findings",
          title: `${open} review finding${open === 1 ? "" : "s"} to settle`,
          tone: "warn",
          actionLabel: "See the findings",
          actionKind: "open_checks",
        });
      } else if (state.blocks.length) {
        state.blocks.forEach((block, index) => {
          tasks.push({
            id: `review-block-${index}`,
            title: block,
            tone: "warn",
          });
        });
      }
    }
  }

  for (const check of input.consistencyChecks) {
    if (check.passed || !check.blocking) continue;
    tasks.push({
      id: `blocking-check-${check.name}`,
      title: titleCase(check.name),
      detail: check.items.length
        ? `${check.items.length} place${check.items.length === 1 ? "" : "s"}`
        : check.detail,
      tone: "warn",
      actionLabel: "See details",
      actionKind: "open_checks",
    });
  }

  return tasks;
}
