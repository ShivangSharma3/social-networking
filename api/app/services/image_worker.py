"""Standalone Pillow decoder. Only the parent service should invoke this script."""

import sys
import warnings
from io import BytesIO

MAX_INPUT = 5 * 1024 * 1024
MAX_PIXELS = 12_000_000
MAX_SIDE = 16_384
SIZE = (512, 512)
TOO_LARGE = 10
INVALID = 11


def main(fmt: str) -> int:
    from PIL import Image, ImageFile, ImageOps, PngImagePlugin

    if sys.platform.startswith("linux"):
        import resource

        # Limit this child only. Never raise an existing platform limit.
        soft, hard = resource.getrlimit(resource.RLIMIT_AS)
        cap = 512 * 1024 * 1024
        if soft == resource.RLIM_INFINITY or soft > cap:
            resource.setrlimit(resource.RLIMIT_AS, (cap, hard))

    Image.MAX_IMAGE_PIXELS = MAX_PIXELS
    ImageFile.LOAD_TRUNCATED_IMAGES = False
    PngImagePlugin.MAX_TEXT_MEMORY = 2 * 1024 * 1024
    warnings.simplefilter("error", Image.DecompressionBombWarning)
    data = sys.stdin.buffer.read(MAX_INPUT + 1)
    if len(data) > MAX_INPUT:
        return TOO_LARGE
    if fmt not in ("JPEG", "PNG"):
        return INVALID
    try:
        with Image.open(BytesIO(data), formats=[fmt]) as probe:
            if max(probe.size) > MAX_SIDE or probe.width * probe.height > MAX_PIXELS:
                return TOO_LARGE
            if probe.format != fmt or getattr(probe, "n_frames", 1) != 1:
                return INVALID
            # Pillow can tolerate a partial final chunk. Require a complete trailer.
            trailer = (
                b"\xff\xd9" if fmt == "JPEG" else b"\x00\x00\x00\x00IEND\xaeB`\x82"
            )
            if not data.endswith(trailer):
                return INVALID
            probe.verify()

        # A verify pass may only examine the container. Force full pixel decoding.
        with Image.open(BytesIO(data), formats=[fmt]) as source:
            source.load()
            ImageOps.exif_transpose(source, in_place=True)
            # Convert palettes before resizing so LANCZOS and transparency work.
            with source.convert("RGBA") as pixels:
                with ImageOps.fit(
                    pixels, SIZE, method=Image.Resampling.LANCZOS, centering=(0.5, 0.5)
                ) as square:
                    raw = square.tobytes()
    except (Image.DecompressionBombError, Image.DecompressionBombWarning):
        return TOO_LARGE
    except (
        OSError,
        ValueError,
        SyntaxError,
        TypeError,
        OverflowError,
        IndexError,
        KeyError,
        EOFError,
    ):
        return INVALID

    # A fresh image cannot inherit EXIF, GPS, text chunks, ICC or XMP.
    with Image.frombytes("RGBA", SIZE, raw) as clean, BytesIO() as output:
        clean.save(
            output, format="WEBP", quality=82, method=4, lossless=False, exact=False
        )
        sys.stdout.buffer.write(output.getvalue())
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1]))
