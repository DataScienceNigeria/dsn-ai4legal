"use client";

import * as React from "react";

import { useRoles } from "@/components/app/session";
import { Button, Notice, Refusal, WorkingModal } from "@/components/ui";
import { api, download } from "@/lib/api";
import { useAction } from "@/lib/hooks";
import type { MatterExportResult } from "@/lib/types-master";
import { formatDateTime } from "@/lib/utils";

export function MatterExport({ matterId }: Readonly<{ matterId: string }>) {
  const { has } = useRoles();
  const [result, setResult] = React.useState<MatterExportResult | null>(null);

  const build = useAction(async () => {
    const created = await api<MatterExportResult>(`/matters/${matterId}/export`, {
      method: "POST",
    });
    setResult(created);
  });

  const save = useAction(async () => {
    if (!result) return;
    await download(result.download_url, `${result.matter_number}-export.zip`);
  });

  if (!has("counsel", "head_of_legal")) return null;

  return (
    <div className="space-y-2">
      <WorkingModal
        open={build.busy}
        title="Building the matter export"
        steps={[
          { label: "Gathering the matter, documents and audit events", after: 0 },
          { label: "Adding stored files to the zip", after: 2 },
          { label: "Writing the manifest", after: 4 },
        ]}
      />
      <Button variant="primary" loading={build.busy} onClick={() => void build.run()}>
        Export matter
      </Button>
      {build.error ? (
        <Refusal title="That export was refused" reason={build.error.message} />
      ) : null}
      {result ? (
        <div className="space-y-2 rounded-md border p-3">
          <Notice tone="good" title="Export ready">
            {`Link valid for 15 minutes until ${formatDateTime(result.expires_at)}.`}
          </Notice>
          <Button variant="primary" loading={save.busy} onClick={() => void save.run()}>
            Download (link valid 15 minutes)
          </Button>
          {save.error ? (
            <Refusal title="That download was refused" reason={save.error.message} />
          ) : null}
        </div>
      ) : null}
    </div>
  );
}
