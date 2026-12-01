from __future__ import annotations

from pathlib import Path

from PIL import Image, UnidentifiedImageError


ALLOWED_IMAGE_TYPES = {
    "JPEG": {".jpg", ".jpeg"},
    "PNG": {".png"},
    "WEBP": {".webp"},
}
MAX_IMAGE_PIXELS = 40_000_000
MAX_IMAGE_EDGE = 8_000


def validate_image_upload(uploaded, *, max_bytes=5 * 1024 * 1024):
    """Return a Persian validation message, or an empty string when safe.

    Validation checks the real decoded image, extension/content agreement,
    dimensions, pixel count and animation. SVG and other active formats are not
    accepted anywhere this helper is used.
    """
    if uploaded is None:
        return ""
    if int(getattr(uploaded, "size", 0) or 0) <= 0:
        return "فایل تصویر خالی است."
    if uploaded.size > max_bytes:
        return f"حجم تصویر نباید بیشتر از {max_bytes // (1024 * 1024)} مگابایت باشد."
    suffix = Path(uploaded.name or "").suffix.lower()
    if suffix not in {ext for extensions in ALLOWED_IMAGE_TYPES.values() for ext in extensions}:
        return "فقط تصویر JPG، PNG یا WEBP مجاز است."
    try:
        uploaded.seek(0)
        with Image.open(uploaded) as image:
            image.verify()
            image_format = (image.format or "").upper()
        uploaded.seek(0)
        with Image.open(uploaded) as image:
            width, height = image.size
            frame_count = int(getattr(image, "n_frames", 1) or 1)
            image.load()
    except (UnidentifiedImageError, OSError, ValueError, Image.DecompressionBombError):
        return "فایل بارگذاری‌شده تصویر سالم و معتبر نیست."
    finally:
        try:
            uploaded.seek(0)
        except Exception:
            pass
    if image_format not in ALLOWED_IMAGE_TYPES or suffix not in ALLOWED_IMAGE_TYPES[image_format]:
        return "پسوند تصویر با محتوای واقعی فایل مطابقت ندارد."
    if width < 16 or height < 16:
        return "ابعاد تصویر بیش از حد کوچک است."
    if width > MAX_IMAGE_EDGE or height > MAX_IMAGE_EDGE or width * height > MAX_IMAGE_PIXELS:
        return "ابعاد یا تعداد پیکسل‌های تصویر بیش از حد مجاز است."
    if frame_count > 1:
        return "تصویر متحرک مجاز نیست؛ یک تصویر ثابت JPG، PNG یا WEBP بارگذاری کنید."
    content_type = (getattr(uploaded, "content_type", "") or "").lower()
    allowed_mimes = {
        "JPEG": {"image/jpeg", "image/pjpeg", ""},
        "PNG": {"image/png", ""},
        "WEBP": {"image/webp", ""},
    }
    if content_type not in allowed_mimes.get(image_format, {""}):
        return "نوع MIME فایل با تصویر بارگذاری‌شده سازگار نیست."
    return ""
