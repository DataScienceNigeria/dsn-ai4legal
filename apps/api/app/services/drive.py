"""Google Drive, where the team reviews a generated agreement.

A person sends a generated draft to the legal Shared Drive with one click. The
platform uploads it into a folder named after the matter, converted to a Google
Doc, and saves the link on the document. A link to a file uploaded by hand is
still accepted. When the review is finished, the platform fetches the file as
it stands at that moment.

All of it goes through a Google service account that is a Contributor on the
Shared Drive named by GOOGLE_DRIVE_SHARED_DRIVE_ID. The token asks for the full
Drive scope because the narrower drive.file scope cannot read a file a person
uploaded by hand; what the account can reach is set by its Shared Drive
membership. It never shares, moves or deletes anything. The key is a file
outside the repository, named by GOOGLE_SERVICE_ACCOUNT_KEY_FILE.
"""

from __future__ import annotations

import json
import re
import secrets
import threading
import time
from dataclasses import dataclass
from urllib.parse import parse_qs, urlsplit

import httpx
import jwt
from fastapi import status

from app.core.config import settings
from app.core.errors import PlatformError, ValidationFailed

SCOPE = "https://www.googleapis.com/auth/drive"
FILES = "https://www.googleapis.com/drive/v3/files"
UPLOAD = "https://www.googleapis.com/upload/drive/v3/files"
FOLDER = "application/vnd.google-apps.folder"
GOOGLE_DOC = "application/vnd.google-apps.document"
DOCX = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
MAX_LINK_LENGTH = 2048
FILE_ID = re.compile(r"^[A-Za-z0-9_-]{20,128}$")
PATH_ID = re.compile(r"^/(?:document|file)/d/([^/]+)")
TIMEOUT = httpx.Timeout(30.0, connect=10.0)

LINK_HINT = (
    "Use the Google Docs or Google Drive link to the file, starting "
    "https://docs.google.com/document/d/ or https://drive.google.com/file/d/."
)


class DriveUnavailable(PlatformError):
    code = "drive_unavailable"

    def __init__(self, detail: str):
        super().__init__(detail, status.HTTP_503_SERVICE_UNAVAILABLE)


class DriveRefused(PlatformError):
    code = "drive_refused"

    def __init__(self, detail: str):
        super().__init__(detail, status.HTTP_422_UNPROCESSABLE_ENTITY)


@dataclass(frozen=True)
class DriveMeta:
    name: str
    mime_type: str
    version: str
    modified_at: str
    modified_by_name: str
    modified_by_email: str
    trashed: bool
    size: int


@dataclass(frozen=True)
class DriveFile:
    data: bytes
    meta: DriveMeta

    @property
    def version(self) -> str:
        return self.meta.version

    @property
    def modified_at(self) -> str:
        return self.meta.modified_at


def file_id_from_link(url: str) -> str:
    """The Drive file ID in a link, or a field error saying what is wrong."""
    link = (url or "").strip()
    if not link:
        raise ValidationFailed("The Drive link has problems.", {"url": "A Drive link is required."})
    if len(link) > MAX_LINK_LENGTH:
        raise ValidationFailed(
            "The Drive link has problems.",
            {"url": f"The link is longer than {MAX_LINK_LENGTH} characters."},
        )
    parts = urlsplit(link)
    host = (parts.hostname or "").lower()
    candidate = ""
    if parts.scheme == "https" and host in {"docs.google.com", "drive.google.com"}:
        match = PATH_ID.match(parts.path)
        if match and (host == "drive.google.com") == match.group(0).startswith("/file/"):
            candidate = match.group(1)
        elif host == "drive.google.com" and parts.path in {"/open", "/uc"}:
            candidate = (parse_qs(parts.query).get("id") or [""])[0]
    if not FILE_ID.match(candidate):
        raise ValidationFailed("The Drive link has problems.", {"url": LINK_HINT})
    return candidate


_token_lock = threading.Lock()
_token: dict = {"value": "", "expires": 0.0}


def _key() -> dict:
    path = settings.google_service_account_key_file
    if not path:
        raise DriveUnavailable(
            "Google Drive is not connected. Set GOOGLE_SERVICE_ACCOUNT_KEY_FILE to the "
            "service account key file."
        )
    try:
        with open(path, encoding="utf-8") as handle:
            key = json.load(handle)
    except (OSError, ValueError) as exc:
        raise DriveUnavailable("The Google service account key file could not be read.") from exc
    if key.get("type") != "service_account" or not key.get("private_key"):
        raise DriveUnavailable("The Google key file is not a service account key.")
    return key


def _access_token() -> str:
    with _token_lock:
        if _token["value"] and _token["expires"] - 60 > time.time():
            return _token["value"]
        key = _key()
        now = int(time.time())
        assertion = jwt.encode(
            {
                "iss": key["client_email"],
                "scope": SCOPE,
                "aud": key["token_uri"],
                "iat": now,
                "exp": now + 3600,
            },
            key["private_key"],
            algorithm="RS256",
            headers={"kid": key.get("private_key_id", "")},
        )
        try:
            response = httpx.post(
                key["token_uri"],
                data={
                    "grant_type": "urn:ietf:params:oauth:grant-type:jwt-bearer",
                    "assertion": assertion,
                },
                timeout=TIMEOUT,
            )
        except httpx.HTTPError as exc:
            raise DriveUnavailable("Google could not be reached. Try again shortly.") from exc
        if response.status_code != 200:
            raise DriveUnavailable(
                "Google refused the service account key. It may have been deleted or disabled."
            )
        body = response.json()
        _token["value"] = body["access_token"]
        _token["expires"] = now + int(body.get("expires_in", 3600))
        return _token["value"]


def _reason(response: httpx.Response) -> str:
    try:
        errors = response.json().get("error", {}).get("errors") or [{}]
        return errors[0].get("reason", "")
    except ValueError:
        return ""


def _get(url: str, params: dict) -> httpx.Response:
    return _request("GET", url, params)


def _request(
    method: str, url: str, params: dict, missing: str | None = None, **kwargs
) -> httpx.Response:
    headers = {"Authorization": f"Bearer {_access_token()}", **kwargs.pop("headers", {})}
    try:
        response = httpx.request(
            method, url, params=params, headers=headers, timeout=TIMEOUT, **kwargs
        )
    except httpx.HTTPError as exc:
        raise DriveUnavailable("Google Drive could not be reached. Try again shortly.") from exc
    if response.status_code == 200:
        return response
    if response.status_code == 404 and missing:
        raise DriveRefused(missing)
    if response.status_code == 404:
        raise DriveRefused(
            "The platform cannot see that file. Check it is in a Shared Drive the "
            "platform's service account is a member of, and that it has not been deleted."
        )
    if response.status_code == 403 and _reason(response) == "exportSizeLimitExceeded":
        raise DriveRefused("That Google Doc is too large for Google to export.")
    if response.status_code == 403 and method != "GET":
        raise DriveRefused(
            "The platform's service account cannot add files to the legal Shared Drive. "
            "Make it a Contributor on that drive."
        )
    if response.status_code == 403:
        raise DriveRefused("The platform's service account is not allowed to read that file.")
    if response.status_code == 401:
        _token["value"] = ""
    raise DriveUnavailable("Google Drive did not answer properly. Try again shortly.")


META_FIELDS = (
    "name,mimeType,version,modifiedTime,trashed,size,lastModifyingUser(displayName,emailAddress)"
)


def _guard_and_log(session, entity, file_id: str, purpose: str = "Google Drive file read") -> None:
    if session is None:
        return
    from app.domain.enums import DataClass
    from app.services import connectors as connector_guard
    from app.services.notifications import log_egress

    connector_guard.ensure_active(session, "google_drive")
    log_egress(
        session,
        "google_drive",
        purpose,
        DataClass.CONFIDENTIAL,
        record_reference=entity,
        result="success",
        detail=file_id,
    )


def metadata(file_id: str, session=None, entity=None) -> DriveMeta:
    """Who changed the file last, when, and its revision, without downloading it."""
    _guard_and_log(session, entity, file_id)
    meta = _get(f"{FILES}/{file_id}", {"supportsAllDrives": "true", "fields": META_FIELDS}).json()
    modifier = meta.get("lastModifyingUser") or {}
    return DriveMeta(
        name=meta.get("name", ""),
        mime_type=meta.get("mimeType", ""),
        version=str(meta.get("version", "")),
        modified_at=meta.get("modifiedTime", ""),
        modified_by_name=modifier.get("displayName", ""),
        modified_by_email=modifier.get("emailAddress", ""),
        trashed=bool(meta.get("trashed")),
        size=int(meta.get("size") or 0),
    )


def service_account_email() -> str:
    try:
        return str(_key().get("client_email", "")).strip().lower()
    except DriveUnavailable:
        return ""


def changed_by_platform(meta: DriveMeta) -> bool:
    """True when the last change is the platform's own, such as Google finishing a conversion.

    The service account only ever uploads, so a revision it made holds no edit by a person.
    """
    email = meta.modified_by_email.strip().lower()
    return bool(email) and email == service_account_email()


def download(file_id: str, meta: DriveMeta, session=None, entity=None) -> DriveFile:
    """The file as it stands now, as a .docx."""
    _guard_and_log(session, entity, file_id)
    if meta.trashed:
        raise DriveRefused("That file is in the Drive bin. Restore it before pulling.")

    limit = settings.dsnlai_max_upload_mb * 1024 * 1024
    if meta.mime_type == GOOGLE_DOC:
        response = _get(f"{FILES}/{file_id}/export", {"mimeType": DOCX})
    elif meta.mime_type == DOCX:
        if meta.size > limit:
            raise DriveRefused(
                f"That file is larger than the {settings.dsnlai_max_upload_mb} MB limit."
            )
        response = _get(f"{FILES}/{file_id}", {"alt": "media", "supportsAllDrives": "true"})
    else:
        raise DriveRefused(
            "That Drive file is not a Google Doc or a Word document, so it cannot be "
            "pulled as an agreement."
        )
    return DriveFile(data=response.content, meta=meta)


def fetch(file_id: str, session=None, entity=None) -> DriveFile:
    meta = metadata(file_id, session=session, entity=entity)
    return download(file_id, meta, session=session, entity=entity)


@dataclass(frozen=True)
class Uploaded:
    file_id: str
    url: str
    meta: DriveMeta


def _shared_drive() -> str:
    drive_id = settings.google_drive_shared_drive_id
    if not drive_id:
        raise DriveUnavailable(
            "No legal Shared Drive is set. Set GOOGLE_DRIVE_SHARED_DRIVE_ID to the ID in "
            "the Shared Drive's address."
        )
    return drive_id


def _quoted(value: str) -> str:
    return value.replace("\\", "\\\\").replace("'", "\\'")


NO_SHARED_DRIVE = (
    "The legal Shared Drive was not found. Check GOOGLE_DRIVE_SHARED_DRIVE_ID and that "
    "the platform's service account is a member of that drive."
)


def matter_folder(name: str) -> str:
    """The ID of the folder at the Shared Drive's root named after the matter, made if missing."""
    drive_id = _shared_drive()
    found = (
        _request(
            "GET",
            FILES,
            {
                "q": (
                    f"name = '{_quoted(name)}' and mimeType = '{FOLDER}' "
                    f"and '{drive_id}' in parents and trashed = false"
                ),
                "corpora": "drive",
                "driveId": drive_id,
                "includeItemsFromAllDrives": "true",
                "supportsAllDrives": "true",
                "fields": "files(id)",
                "orderBy": "createdTime",
                "pageSize": "1",
            },
            missing=NO_SHARED_DRIVE,
        )
        .json()
        .get("files")
        or []
    )
    if found:
        return found[0]["id"]
    created = _request(
        "POST",
        FILES,
        {"supportsAllDrives": "true", "fields": "id"},
        missing=NO_SHARED_DRIVE,
        json={"name": name, "mimeType": FOLDER, "parents": [drive_id]},
    )
    return created.json()["id"]


def upload_google_doc(folder: str, name: str, data: bytes, session=None, entity=None) -> Uploaded:
    """Upload a .docx into the folder, converted to a Google Doc."""
    _guard_and_log(session, entity, name, "Google Drive file upload")
    boundary = f"dsnlai-{secrets.token_hex(12)}"
    metadata_part = json.dumps({"name": name, "mimeType": GOOGLE_DOC, "parents": [folder]})
    body = (
        (
            f"--{boundary}\r\nContent-Type: application/json; charset=UTF-8\r\n\r\n"
            f"{metadata_part}\r\n--{boundary}\r\nContent-Type: {DOCX}\r\n\r\n"
        ).encode()
        + data
        + f"\r\n--{boundary}--\r\n".encode()
    )
    file = _request(
        "POST",
        UPLOAD,
        {
            "uploadType": "multipart",
            "supportsAllDrives": "true",
            "fields": f"id,webViewLink,{META_FIELDS}",
        },
        missing=NO_SHARED_DRIVE,
        content=body,
        headers={"Content-Type": f"multipart/related; boundary={boundary}"},
    ).json()
    modifier = file.get("lastModifyingUser") or {}
    return Uploaded(
        file_id=file["id"],
        url=file.get("webViewLink") or f"https://docs.google.com/document/d/{file['id']}/edit",
        meta=DriveMeta(
            name=file.get("name", name),
            mime_type=file.get("mimeType", GOOGLE_DOC),
            version=str(file.get("version", "")),
            modified_at=file.get("modifiedTime", ""),
            modified_by_name=modifier.get("displayName", ""),
            modified_by_email=modifier.get("emailAddress", ""),
            trashed=False,
            size=0,
        ),
    )
