"""Build packages, on local disk, in S3 or in Vercel Blob. Keys always start with the organization."""

from __future__ import annotations

import io
import uuid
import zipfile
from functools import lru_cache
from pathlib import Path
from typing import Any

from .config import settings


def _key(org_id: uuid.UUID, revision_id: uuid.UUID) -> str:
    return f"{org_id}/{revision_id}.zip"


@lru_cache(maxsize=1)
def _s3() -> Any:
    import boto3

    return boto3.client("s3")


def save(org_id: uuid.UUID, revision_id: uuid.UUID, data: bytes) -> None:
    s = settings()
    if s.s3_bucket:
        _s3().put_object(Bucket=s.s3_bucket, Key=s.s3_prefix + _key(org_id, revision_id), Body=data, ServerSideEncryption="aws:kms")
        return
    if s.vercel_blob:
        from vercel.blob import sync as blob

        blob.put_blob(s.s3_prefix + _key(org_id, revision_id), data, access="private", content_type="application/zip", allow_overwrite=True)
        return
    path = s.storage_dir / _key(org_id, revision_id)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(".part")
    temporary.write_bytes(data)
    temporary.replace(path)


def load(org_id: uuid.UUID, revision_id: uuid.UUID) -> bytes | None:
    s = settings()
    if s.s3_bucket:
        client = _s3()
        try:
            body: bytes = client.get_object(Bucket=s.s3_bucket, Key=s.s3_prefix + _key(org_id, revision_id))["Body"].read()
        except client.exceptions.NoSuchKey:
            return None
        return body
    if s.vercel_blob:
        from vercel.blob import BlobNotFoundError
        from vercel.blob import sync as blob

        try:
            return blob.get_blob(s.s3_prefix + _key(org_id, revision_id), access="private").body
        except BlobNotFoundError:
            return None
    path: Path = s.storage_dir / _key(org_id, revision_id)
    return path.read_bytes() if path.is_file() else None


def remove(org_id: uuid.UUID, revision_id: uuid.UUID) -> None:
    s = settings()
    if s.s3_bucket:
        _s3().delete_object(Bucket=s.s3_bucket, Key=s.s3_prefix + _key(org_id, revision_id))
    elif s.vercel_blob:
        from vercel.blob import sync as blob

        blob.delete_blob(s.s3_prefix + _key(org_id, revision_id))
    else:
        (s.storage_dir / _key(org_id, revision_id)).unlink(missing_ok=True)


def listing(package: bytes) -> list[dict[str, Any]]:
    with zipfile.ZipFile(io.BytesIO(package)) as z:
        return [{"path": i.filename.split("/", 1)[1], "size": i.file_size} for i in z.infolist()]


def member(package: bytes, path: str) -> bytes | None:
    """Looks the name up in the archive's own index, so a crafted path has nothing to traverse."""
    with zipfile.ZipFile(io.BytesIO(package)) as z:
        for i in z.infolist():
            if i.filename.split("/", 1)[1] == path:
                return z.read(i)
    return None
