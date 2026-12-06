from dataclasses import dataclass
from io import BytesIO
from typing import Literal

from PIL import Image, ImageFilter, ImageOps, ImageStat, UnidentifiedImageError

from ecoreason_api.farms import FarmContract
from ecoreason_api.settings import Settings

IMAGE_TYPES = {"JPEG": "image/jpeg", "PNG": "image/png", "WEBP": "image/webp"}
MIN_EDGE = 64


class ImageRejected(ValueError):
    def __init__(self, status_code: int, detail: str):
        super().__init__(detail)
        self.status_code = status_code


class ImageQuality(FarmContract):
    width: int
    height: int
    processed_width: int
    processed_height: int
    exposure: Literal["dark", "bright", "balanced"]
    low_edge_detail: bool
    suitable_for_screening: bool


@dataclass(frozen=True)
class PreparedImage:
    jpeg: bytes
    quality: ImageQuality


def prepare_image(data: bytes, content_type: str, settings: Settings) -> PreparedImage:
    if len(data) > settings.vision_max_image_bytes:
        raise ImageRejected(413, "Image exceeds the upload size limit.")
    if content_type not in IMAGE_TYPES.values():
        raise ImageRejected(415, "Upload a JPEG, PNG or WEBP image.")
    try:
        with Image.open(BytesIO(data), formats=list(IMAGE_TYPES)) as image:
            if IMAGE_TYPES[image.format] != content_type:
                raise ImageRejected(415, "Image contents do not match the declared MIME type.")
            width, height = image.size
            if max(width, height) > settings.vision_max_edge or width * height > settings.vision_max_pixels:
                raise ImageRejected(413, "Image exceeds the dimension or pixel limit.")
            if min(width, height) < MIN_EDGE:
                raise ImageRejected(422, "Image is too small for screening.")
            if getattr(image, "n_frames", 1) != 1:
                raise ImageRejected(415, "Upload a single-frame image.")
            image.verify()
        with Image.open(BytesIO(data), formats=list(IMAGE_TYPES)) as image:
            normalized = ImageOps.exif_transpose(image).convert("RGB")
    except Image.DecompressionBombError:
        raise ImageRejected(413, "Image exceeds the safe decoding limit.") from None
    except ImageRejected:
        raise
    except (UnidentifiedImageError, OSError, SyntaxError, OverflowError, ValueError):
        raise ImageRejected(422, "The image is corrupt or unsupported.") from None

    width, height = normalized.size
    normalized.thumbnail((1280, 1280), Image.Resampling.LANCZOS)
    gray = normalized.convert("L")
    gray.thumbnail((256, 256), Image.Resampling.LANCZOS)
    luminance = ImageStat.Stat(gray).mean[0]
    exposure = "dark" if luminance < 35 else "bright" if luminance > 225 else "balanced"
    low_detail = True
    if min(gray.size) >= 8:
        edges = gray.filter(ImageFilter.FIND_EDGES).crop((1, 1, gray.width - 1, gray.height - 1))
        low_detail = ImageStat.Stat(edges).stddev[0] < 5
    quality = ImageQuality(
        width=width, height=height, processed_width=normalized.width, processed_height=normalized.height,
        exposure=exposure, low_edge_detail=low_detail,
        suitable_for_screening=exposure == "balanced" and not low_detail,
    )
    normalized.info.clear()
    with BytesIO() as buffer:
        normalized.save(buffer, format="JPEG", quality=85)
        return PreparedImage(jpeg=buffer.getvalue(), quality=quality)
