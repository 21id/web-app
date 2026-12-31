import base64
import binascii
from hashlib import sha256
from io import BytesIO
from threading import BoundedSemaphore
from uuid import uuid4

from fastapi import HTTPException
from PIL import Image, ImageOps

from .sessions import now

MAX_BYTES = 5 * 1024 * 1024


def clean_photo(content: bytes):
    if len(content) > MAX_BYTES:
        raise HTTPException(413, "Maximum photo size is 5 MiB")
    try:
        with Image.open(BytesIO(content), formats=["JPEG", "PNG", "WEBP"]) as image:
            if image.width * image.height > 24000000:
                raise ValueError
            image.thumbnail((1600, 1600))
            layer = ImageOps.exif_transpose(image).convert("RGBA")
            # JPEG has no transparency: without this, clear pixels turn black.
            photo = Image.new("RGB", layer.size, "white")
            photo.paste(layer, mask=layer)
            output = BytesIO()
            photo.save(output, format="JPEG", quality=90)
            return output.getvalue()
    except Image.DecompressionBombError, ValueError, OSError, SyntaxError:
        raise HTTPException(422, "Choose a JPEG, PNG or WebP photo") from None


MESSAGE_UPLOAD_BYTES = 10 * 1024 * 1024
MESSAGE_SIDE = 2560


def message_image(content: bytes, max_pixels: int = 40_000_000):
    """A picture for a Telegram message: `(jpeg, width, height)` without metadata."""
    if len(content) > MESSAGE_UPLOAD_BYTES:
        raise HTTPException(
            413, {"code": "image_too_large", "message": "Maximum image size is 10 MB"}
        )
    try:
        with Image.open(BytesIO(content), formats=["JPEG", "PNG", "WEBP"]) as image:
            # Telegram refuses photos more than 20 times longer than wide.
            if image.width * image.height > max_pixels or max(image.size) > 20 * min(
                image.size
            ):
                raise ValueError
            image.draft("RGB", (MESSAGE_SIDE, MESSAGE_SIDE))
            layer = ImageOps.exif_transpose(image)
            layer.thumbnail((MESSAGE_SIDE, MESSAGE_SIDE))
            layer = layer.convert("RGBA")
    except Image.DecompressionBombError, ValueError, OSError, SyntaxError:
        raise HTTPException(
            422,
            {"code": "invalid_image", "message": "Choose a JPEG, PNG or WebP image"},
        ) from None
    photo = Image.new("RGB", layer.size, "white")
    photo.paste(layer, mask=layer)
    for quality in (90, 80, 65, 40):
        output = BytesIO()
        photo.save(output, format="JPEG", quality=quality)
        if output.tell() <= MAX_BYTES:
            break
    return output.getvalue(), *photo.size


# The longest base64 picture an app may send with a message.
MESSAGE_BASE64 = 700_000
# A small file can declare a huge picture, and apps call many at a time: the size
# is read from the header, and few are decoded at once.
APP_IMAGE_PIXELS = 12_000_000
DECODES = BoundedSemaphore(2)
DECODE_WAIT = 2
# Telegram's limit for a photo caption, in UTF-16 units.
MAX_CAPTION = 1024


def caption_units(text):
    return len(text.encode("utf-16-le")) // 2


def fits_message_caption(header, text):
    """A platform header and the text under one picture."""
    if caption_units(f"{header}\n\n{text}") > MAX_CAPTION:
        raise HTTPException(
            422,
            {
                "code": "caption_too_long",
                "message": "With an image, the text and its header are too long",
            },
        )


def encoded_image(text: str):
    """A base64 picture from an app, re-encoded: `(jpeg, stored metadata)`."""
    try:
        content = base64.b64decode(text, validate=True)
    except binascii.Error, ValueError:
        raise HTTPException(
            422,
            {"code": "invalid_image", "message": "Choose a JPEG, PNG or WebP image"},
        ) from None
    if not DECODES.acquire(timeout=DECODE_WAIT):
        raise HTTPException(
            429, {"code": "rate_limited", "message": "Too many images. Try again."}
        )
    try:
        data, width, height = message_image(content, APP_IMAGE_PIXELS)
    finally:
        DECODES.release()
    return data, {"sha256": sha256(data).hexdigest(), "width": width, "height": height}


def store_message_image(db, message_id, app_id, data, image, session=None):
    """The one picture of an app's message, which the bot sends; kept 30 days."""
    db.message_images.insert_one(
        {
            "_id": message_id,
            "app_id": app_id,
            "data": data,
            **image,
            "created_at": now(),
        },
        session=session,
    )


# The portrait on the card is 3:4 and about 29 mm wide: 600 pixels print sharply.
CARD_WIDTH, CARD_HEIGHT = 600, 800
CARD_PHOTO = {
    "min_width": CARD_WIDTH,
    "min_height": CARD_HEIGHT,
    "ratio": "3:4",
    "max_bytes": MAX_BYTES,
    "formats": ["image/jpeg", "image/png", "image/webp"],
}


def refused(code, message, *rules):
    detail = {"code": code, "message": message, **{r: CARD_PHOTO[r] for r in rules}}
    return HTTPException(422, detail)


def card_photo(content: bytes):
    """A photo that can be printed: cropped to the card's portrait and large enough."""
    clean = clean_photo(content)
    with Image.open(BytesIO(clean)) as image:
        width, height = image.size
    if width < CARD_WIDTH or height < CARD_HEIGHT:
        raise refused(
            "photo_too_small",
            "The photo is too small to print.",
            "min_width",
            "min_height",
        )
    if abs(width / height - 3 / 4) > 0.01:
        raise refused("photo_wrong_shape", "Crop the photo to 3:4.", "ratio")
    return clean


def save_card_photo(state, uid, data):
    """The student's photo for the card; the profile photo stays as it is."""
    key = f"profiles/print/{uuid4()}.jpg"
    bucket = state.settings.s3_bucket
    body = card_photo(data)
    state.s3.put_object(Bucket=bucket, Key=key, Body=body, ContentType="image/jpeg")
    old = state.db.web_profiles.find_one_and_update(
        {"_id": uid}, {"$set": {"card_photo": key}}, upsert=True
    )
    # An order prints its own copy, so the replaced draft is not needed any more.
    if old and old.get("card_photo"):
        state.s3.delete_object(Bucket=bucket, Key=old["card_photo"])


def drop_portrait(state, key):
    """Delete a replaced print portrait unless a card or an order still shows it."""
    if not key or not key.startswith("profiles/print/"):
        return
    db = state.db
    for collection, field in (
        (db.physical_cards, "details.photo"),
        (db.web_card_orders, "details.photo"),
        (db.web_profiles, "card_photo"),
    ):
        if collection.find_one({field: key}, {"_id": 1}):
            return
    state.s3.delete_object(Bucket=state.settings.s3_bucket, Key=key)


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
