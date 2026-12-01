"""Profile photo checks and clean-up.

Every upload is decoded and re-encoded as a square JPEG. That proves it really
is an image and drops hidden data such as the GPS position phones embed.
"""
import io

from django.core.exceptions import ValidationError
from django.core.files.base import ContentFile
from PIL import Image, ImageOps

MAX_BYTES = 5 * 1024 * 1024
MAX_PIXELS = 40_000_000          # about 40 megapixels: larger than any phone's normal photo
FORMATS = ('JPEG', 'PNG', 'WEBP')
SIZE = 512


def clean_photo(upload):
    """Return a ContentFile with the cleaned JPEG, or raise ValidationError."""
    if upload.size > MAX_BYTES:
        raise ValidationError('That photo is larger than 5 MB. Choose a smaller one.')
    not_image = ValidationError('Choose a JPEG, PNG or WebP photo.')
    try:
        upload.seek(0)
        with Image.open(upload, formats=FORMATS) as img:
            if img.width * img.height > MAX_PIXELS:
                raise ValidationError('That photo has too many pixels. Choose a smaller one.')
            img = ImageOps.exif_transpose(img).convert('RGBA')
            img = ImageOps.fit(img, (SIZE, SIZE), Image.Resampling.LANCZOS)
            flat = Image.new('RGB', img.size, 'white')
            flat.paste(img, mask=img.getchannel('A'))
    except ValidationError:
        raise
    except Exception:            # Pillow raises many error types for damaged or hostile files
        raise not_image
    out = io.BytesIO()
    flat.save(out, 'JPEG', quality=88, optimize=True)
    return ContentFile(out.getvalue(), name='photo.jpg')
