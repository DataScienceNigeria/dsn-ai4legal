"use client";

import { DocumentOverview } from "@/components/app/document-overview";
import { Refusal, Spinner } from "@/components/ui";
import { useApi, useRouteParams } from "@/lib/hooks";
import type { DocumentIntegrity, DocumentRecord } from "@/lib/types";

export default function DocumentScreen() {
  const { documentId } = useRouteParams<{ documentId: string }>();
  const { data, error, reload } = useApi<DocumentRecord>(`/documents/${documentId}`);
  const integrity = useApi<DocumentIntegrity>(`/documents/${documentId}/integrity`);

  if (error) return <Refusal title="That document was not found" reason={error.message} />;
  if (data?.id !== documentId) return <Spinner />;

  return (
    <DocumentOverview key={data.id} document={data} integrity={integrity} onChange={reload} />
  );
}
