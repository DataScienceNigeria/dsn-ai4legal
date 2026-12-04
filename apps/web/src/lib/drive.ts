/*
  Mirrors file_id_from_link in apps/api/app/services/drive.py. The server
  check is the one that counts; this one answers before the request is sent.
*/
const FILE_ID = /^[A-Za-z0-9_-]{20,128}$/;
const MAX_LINK_LENGTH = 2048;

export const DRIVE_LINK_HINT =
  "Use the Google Docs or Google Drive link to the file, starting https://docs.google.com/document/d/ or https://drive.google.com/file/d/.";

export function driveLinkProblem(value: string): string | null {
  const link = value.trim();
  if (!link) return "A Drive link is required.";
  if (link.length > MAX_LINK_LENGTH) return `The link is longer than ${MAX_LINK_LENGTH} characters.`;
  let url: URL;
  try {
    url = new URL(link);
  } catch {
    return DRIVE_LINK_HINT;
  }
  const host = url.hostname.toLowerCase();
  if (url.protocol !== "https:" || (host !== "docs.google.com" && host !== "drive.google.com")) {
    return DRIVE_LINK_HINT;
  }
  const path = /^\/(document|file)\/d\/([^/]+)/.exec(url.pathname);
  let candidate = "";
  if (path && (host === "drive.google.com") === (path[1] === "file")) candidate = path[2];
  else if (host === "drive.google.com" && (url.pathname === "/open" || url.pathname === "/uc")) {
    candidate = url.searchParams.get("id") ?? "";
  }
  return FILE_ID.test(candidate) ? null : DRIVE_LINK_HINT;
}
