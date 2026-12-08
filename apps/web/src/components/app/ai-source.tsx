"use client";

import * as React from "react";

import { Mono } from "@/components/ui";
import type { AiSource } from "@/lib/types-audit";
import { titleCase } from "@/lib/utils";

export function sourceLabel(source: AiSource): string {
  const parts: string[] = [];
  if (source.document_id) {
    parts.push(source.document_version ? `v${source.document_version}` : "");
  }
  if (source.clause_code) {
    parts.push(`clause ${source.clause_code}`);
  }
  if (!parts.length) return source.reference;
  const head = source.document_id
    ? `Source: ${source.reference}${source.document_version ? ` v${source.document_version}` : ""}`
    : `Source: ${source.reference}`;
  return source.clause_code ? `${head}, clause ${source.clause_code}` : head;
}

export function AiSourceLine({ source }: Readonly<{ source: AiSource }>) {
  return (
    <div className="flex items-baseline gap-2 text-sm">
      <Mono>{sourceLabel(source)}</Mono>
      <span className="text-muted-foreground">
        {titleCase(source.kind)}
        {source.detail ? `, ${source.detail}` : ""}
      </span>
    </div>
  );
}
