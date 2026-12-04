"use client";

import { useParams, useSearchParams } from "next/navigation";
import { GuidedRequest } from "@/components/app/guided-request";
import { LegacyRequest } from "@/components/app/legacy-request";
import { Empty, Spinner } from "@/components/ui";
import { useApi } from "@/lib/hooks";
import type { RequestType } from "@/lib/types";

type Held = { guided: boolean };

export default function NewRequest() {
  const { code } = useParams<{ code: string }>();
  const editing = useSearchParams().get("request");
  const types = useApi<RequestType[]>("/requests/types");
  const existing = useApi<Held>(editing ? `/requests/${editing}` : null);

  if (types.loading || existing.loading) return <Spinner />;
  const type = types.data?.find((item) => item.code === code);
  if (existing.data && !existing.data.guided) return <LegacyRequest />;
  if (!type)
    return (
      <Empty
        title="That request type is not available"
        detail="Choose another option on the portal home."
      />
    );
  return <GuidedRequest type={type} editing={editing} />;
}
