"""
GET /api/v1/uploads/presigned — get a presigned URL for direct-to-storage upload.

Auth: Bearer token required.
Phase 1: files are uploaded inline via POST /api/v1/reviews (multipart).
Phase 2: this endpoint will return real S3/R2 presigned PUT URLs.
"""

from fastapi import APIRouter, Depends, HTTPException, Request

from ...core.config import settings
from ...core.deps import get_current_user
from ...core.rate_limit import limiter
from ...models.user import User
from ...schemas import PresignedUrlResponse

router = APIRouter(prefix="/uploads", tags=["uploads"])


@router.get("/presigned", response_model=PresignedUrlResponse)
@limiter.limit("30/minute")
async def get_presigned_url(
    request: Request,
    filename: str,
    review_id: str,
    current_user: User = Depends(get_current_user),
) -> PresignedUrlResponse:
    """
    Returns a presigned upload URL.

    - S3 mode: returns a pre-signed S3/R2 PUT URL.
    - Local mode: 501 — upload via POST /api/v1/reviews (multipart).
    """
    if settings.storage_backend != "s3":
        raise HTTPException(
            status_code=501,
            detail="Presigned URLs require STORAGE_BACKEND=s3. Use multipart upload via POST /api/v1/reviews.",
        )

    import boto3  # type: ignore
    s3 = boto3.client(
        "s3",
        endpoint_url=settings.s3_endpoint_url or None,
        aws_access_key_id=settings.aws_access_key_id,
        aws_secret_access_key=settings.aws_secret_access_key,
    )
    file_key = f"uploads/{review_id}/{filename}"
    presigned = s3.generate_presigned_url(
        ClientMethod="put_object",
        Params={"Bucket": settings.s3_bucket, "Key": file_key},
        ExpiresIn=600,
    )
    return PresignedUrlResponse(
        upload_url=presigned,
        method="PUT",
        fields={},
        file_key=file_key,
        expires_in=600,
    )
