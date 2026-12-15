"use client";

import { Button } from "@/components/ui";
import type { ApiError } from "@/lib/api";

export function isOutdated(error: ApiError | null | undefined): boolean {
  return error?.problem.code === "request_changed";
}

export function LoadLatest({
  error,
  onLoad,
}: Readonly<{ error: ApiError | null | undefined; onLoad?: () => void }>) {
  if (!onLoad || !isOutdated(error)) return null;
  return (
    <Button type="button" variant="primary" onClick={onLoad}>
      Load the latest version
    </Button>
  );
}
