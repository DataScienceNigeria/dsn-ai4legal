"use client";

import { useParams, useSearchParams } from "next/navigation";
import { GuidedRequest } from "@/components/app/guided-request";
import { LegacyRequest } from "@/components/app/legacy-request";
import { ScrollJump } from "@/components/app/scroll-jump";
import { UUID_PATTERN } from "@/components/app/notifications";
import { Empty, Spinner } from "@/components/ui";
import { useApi } from "@/lib/hooks";
import type { RequestType } from "@/lib/types";

type Held = { guided: boolean };

export default function NewRequest() {
  const { code } = useParams<{ code: string }>();
  const params = useSearchParams();
  const asked = params.get("request");
  const editing = asked && UUID_PATTERN.test(asked) ? asked : null;
  const from = params.get("from");
  const raisedFrom =
    !editing && from && UUID_PATTERN.test(from) ? from : null;
  const types = useApi<RequestType[]>("/requests/types");
  const existing = useApi<Held>(
    editing ? `/requests/${encodeURIComponent(editing)}` : null,
  );

  if (types.loading || existing.loading) return <Spinner />;
  const type = types.data?.find((item) => item.code === code);
  if (existing.data && !existing.data.guided)
    return (
      <>
        <LegacyRequest />
        <ScrollJump />
      </>
    );
  if (!type)
    return (
      <Empty
        title="That request type is not available"
        detail="Choose another option on the portal home."
      />
    );
  return (
    <>
      <GuidedRequest type={type} editing={editing} raisedFrom={raisedFrom} />
      <ScrollJump />
    </>
  );
}
