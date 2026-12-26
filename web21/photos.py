from io import BytesIO
from uuid import uuid4

from fastapi import HTTPException
from PIL import Image, ImageOps


def clean_photo(content: bytes):
    if len(content) > 5 * 1024 * 1024:
        raise HTTPException(413, "Maximum photo size is 5 MiB")
    try:
        with Image.open(BytesIO(content), formats=["JPEG", "PNG", "WEBP"]) as image:
            if image.width * image.height > 24000000:
                raise ValueError
            image.thumbnail((1600, 1600))
            photo = ImageOps.exif_transpose(image).convert("RGB")
            photo.info.clear()
            output = BytesIO()
            photo.save(output, format="JPEG", quality=90)
            return output.getvalue()
    except Image.DecompressionBombError, ValueError, OSError, SyntaxError:
        raise HTTPException(422, "Choose a JPEG, PNG or WebP photo") from None


def upload(state, uid, data):
    key = f"profiles/{uuid4()}.jpg"
    bucket = state.settings.s3_bucket
    state.s3.put_object(
        Bucket=bucket, Key=key, Body=clean_photo(data), ContentType="image/jpeg"
    )
    old = state.db.web_profiles.find_one_and_update(
        {"_id": uid}, {"$set": {"photo": key}}, upsert=True
    )
    if old and old.get("photo"):
        state.s3.delete_object(Bucket=bucket, Key=old["photo"])


def photo_url(state, key):
    """A short-lived URL; only hand it to signed-in students."""
    if not key:
        return None
    return state.s3.generate_presigned_url(
        "get_object",
        Params={"Bucket": state.settings.s3_bucket, "Key": key},
        ExpiresIn=600,
    )
