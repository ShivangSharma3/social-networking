from io import BytesIO
from subprocess import TimeoutExpired

import pytest
from PIL import Image, PngImagePlugin

from app.core.exceptions import (
    InvalidPicture,
    PictureTooLarge,
    ProcessingUnavailable,
    UnsupportedPicture,
)
from app.services import image_processor as processor
from app.services.image_processor import process_picture
from app.services.image_worker import MAX_INPUT


def encoded(image, fmt="PNG", **options):
    data = BytesIO()
    image.save(data, format=fmt, **options)
    data.seek(0)
    return data


def decode(data):
    image = Image.open(BytesIO(data))
    image.load()
    assert image.format == "WEBP" and image.size == (512, 512) and image.n_frames == 1
    assert not image.getexif() and not {
        "exif",
        "icc_profile",
        "xmp",
        "comment",
    }.intersection(image.info)
    return image


def test_jpeg_correct_orientation_before_discarding_exif_and_gps():
    image = Image.new("RGB", (1200, 600), "green")
    image.paste("red", (300, 0, 600, 600))
    image.paste("blue", (600, 0, 900, 600))
    exif = Image.Exif()
    exif[274] = 6
    exif[315] = "PRIVATE_ARTIST"
    exif[34853] = {1: "N", 2: (10, 20, 30)}
    source = encoded(image, "JPEG", exif=exif, comment=b"PRIVATE_COMMENT")
    assert Image.open(source).getexif().get_ifd(34853)[1] == "N"
    source.seek(0)
    result = process_picture(source, "image/jpeg")
    assert b"PRIVATE" not in result and b"EXIF" not in result
    with decode(result) as out:
        # The green edges must be cropped. The red left half rotates to the top.
        assert out.getpixel((256, 12))[0] > 220
        assert out.getpixel((256, 500))[2] > 220


def test_png_alpha_and_metadata():
    png = PngImagePlugin.PngInfo()
    png.add_text("Comment", "PRIVATE_COMMENT")
    png.add_itxt("XML:com.adobe.xmp", "PRIVATE_XMP")
    image = Image.new("RGBA", (300, 600), (0, 0, 0, 0))
    image.paste("yellow", (150, 150, 300, 450))
    source = encoded(image, pnginfo=png, icc_profile=b"PRIVATE_PROFILE")
    result = process_picture(source, "image/png")
    assert b"PRIVATE" not in result
    with decode(result) as out:
        assert out.getpixel((20, 256))[3] == 0
        assert out.getpixel((490, 256))[3] == 255


@pytest.mark.parametrize("mime", [None, "image/svg+xml", "image/gif", "image/jpeg"])
def test_mime_must_match_png(mime):
    with pytest.raises(UnsupportedPicture):
        process_picture(encoded(Image.new("RGB", (20, 20))), mime)


@pytest.mark.parametrize("fmt", ["JPEG", "PNG"])
def test_truncated_and_false_headers(fmt):
    data = encoded(Image.new("RGB", (200, 200)), fmt).getvalue()
    for bad in [b"", data[:-1], data[:10] + b"not an image"]:
        with pytest.raises(InvalidPicture):
            process_picture(BytesIO(bad), "image/" + fmt.lower())


def test_animation_rejected():
    src = encoded(
        Image.new("RGB", (40, 40), "green"),
        save_all=True,
        append_images=[Image.new("RGB", (40, 40), "red")],
    )
    with pytest.raises(InvalidPicture):
        process_picture(src, "image/png")


def test_bounded_reader_stops_after_one_excess_byte():
    stream = BytesIO(b"x" * (MAX_INPUT + 999))
    with pytest.raises(PictureTooLarge):
        process_picture(stream, "image/jpeg")
    assert stream.tell() == MAX_INPUT + 1


@pytest.mark.parametrize("size", [(4000, 3001), (1, 16385)])
def test_dimensions(size):
    with pytest.raises(PictureTooLarge):
        process_picture(encoded(Image.new("1", size)), "image/png")


def test_inclusive_pixel_limit():
    decode(process_picture(encoded(Image.new("1", (4000, 3000))), "image/png")).close()


def test_timeout_releases_worker_slot(monkeypatch):
    def timeout(*args, **kwargs):
        raise TimeoutExpired("worker", 10)

    with monkeypatch.context() as patch:
        patch.setattr(processor.subprocess, "run", timeout)
        for _ in range(3):
            with pytest.raises(ProcessingUnavailable):
                process_picture(encoded(Image.new("RGB", (5, 5))), "image/png")
    decode(process_picture(encoded(Image.new("RGB", (5, 5))), "image/png")).close()


def test_corrupt_png_with_intact_header_and_trailer():
    raw = bytearray(encoded(Image.new("RGB", (30, 30))).getvalue())
    raw[raw.index(b"IDAT") + 5] ^= 1
    with pytest.raises(InvalidPicture):
        process_picture(BytesIO(raw), "image/png")


def test_busy_worker_rejects_without_reading():
    stream = BytesIO(b"untouched")
    with processor._slots, processor._slots:
        with pytest.raises(ProcessingUnavailable):
            process_picture(stream, "image/jpeg")
    assert stream.tell() == 0


@pytest.mark.parametrize(
    "error,status,code",
    [
        (PictureTooLarge, 413, "PICTURE_TOO_LARGE"),
        (UnsupportedPicture, 415, "UNSUPPORTED_MEDIA_TYPE"),
        (InvalidPicture, 422, "INVALID_PICTURE_REQUEST"),
        (ProcessingUnavailable, 503, "SERVICE_UNAVAILABLE"),
    ],
)
def test_safe_errors(error, status, code):
    import asyncio
    import json

    from app.core.handlers import handle_app_error

    response = asyncio.run(handle_app_error(None, error("sensitive decoder error")))
    assert response.status_code == status
    assert json.loads(response.body)["error"]["code"] == code
    assert b"sensitive" not in response.body
