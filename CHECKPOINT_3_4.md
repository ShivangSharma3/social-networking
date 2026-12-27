# Checkpoint 3.4 · From a private upload to a WebP avatar

The backend can now turn a binary JPEG or PNG stream into one 512 × 512 WebP. The HTTP endpoint and cleanup worker are scheduled for 3.5. There is no upload control in this release.

## 1 · Install the decoder

[requirements.in](api/requirements.in) declares Pillow. [requirements.txt](api/requirements.txt) pins Pillow 13.0.0 for reproducible installs. [requirements-storage-test.txt](api/requirements-storage-test.txt) gives the isolated Moto check the same encoder. From api with the backend virtual environment active, check WebP support with the following command.

```sh
python -c 'from PIL import features; print(features.check("webp"))'
```

## 2 · Limit the input before decoding

[image_processor.py](api/app/services/image_processor.py) is the entry point for a synchronous caller. It accepts a binary stream at its current position and the declared content type. The caller owns the stream and must close it. The service never uses a client filename for type detection or storage.

```python
from app.services.image_processor import process_picture

with open("portrait.jpg", "rb") as source:
    webp = process_picture(source, "image/jpeg")
```

1. Accept image/jpeg or image/png. Compare the declaration to signature bytes. A renamed GIF still has a different signature. A signature alone cannot establish that the body is a usable image.
2. Read in chunks of up to 64 KiB. Stop at 5,242,881 bytes, one byte beyond the 5 MiB maximum. The actual byte count takes precedence over any size declared by the sender.
3. Allow two processing slots per API process. A third simultaneous request fails fast before reading. Each decoder gets a ten-second subprocess timeout. The earlier input stream read needs its own request deadline at the HTTP boundary.
4. Send the bounded input to a short-lived Python subprocess over stdin. The child receives an empty environment, a fixed script path and an allowlisted format. The parent checks that returned bytes satisfy the storage adapter's WebP size and header checks. It releases the slot on success, rejection or timeout.

The child isolates decoder crashes and global Pillow settings. It runs with the application's OS permissions and is **not a security sandbox**. Linux children also lower their virtual address-space limit to at most 512 MiB. This Linux-specific limit was not exercised on the Mac. Tune the number of processes and slots against the memory available on Render.

## 3 · Decode and validate the image

[image_worker.py](api/app/services/image_worker.py) restricts Pillow to the declared decoder. It checks the actual format, allows one frame, requires a complete JPEG or PNG trailer and calls verify(). It then reopens the same bytes and calls load() so the pixel decoder actually runs. A strict trailer check also rejects files with appended bytes. These checks cannot guarantee detection of every defect a codec may tolerate.

A 4,000 × 3,000 picture contains 12 million pixels. At four bytes per RGBA pixel, that is 48 MB for just one buffer. A small compressed file can still expand dramatically. The worker rejects Pillow decompression-bomb warnings and errors, caps pixel area at 12 million, limits either edge to 16,384 pixels and limits the PNG decoder's text-memory setting to 2 MiB. The edge cap catches extreme aspect ratios even when total area is small.

## 4 · Orient, crop and resize

A phone may store sideways pixels with instructions to rotate them. ImageOps.exif_transpose applies that rotation or reflection while the orientation tag is still available. Converting to RGBA lets palette images use high-quality resampling and retains transparency.

[ImageOps.fit](https://pillow.readthedocs.io/en/stable/reference/ImageOps.html) uses center coordinates (0.5, 0.5) and the LANCZOS resampling filter. For a 1,600 × 900 picture the center region is 900 × 900. The crop discards 350 pixels on each side and scales the square to 512 × 512. A portrait loses equal portions above and below. Small pictures are enlarged. Center cropping can cut off an off-center subject, so the editor should preview the crop in 3.6.

## 5 · Discard metadata and encode

The worker copies only the finished RGBA pixels into a new Image.frombytes image. It supplies no original EXIF, GPS, XMP, comments or ICC profile to the encoder. Embedded text visible in the pixels remains visible. Dropping a custom color profile can change appearance.

WebP quality 82 and method 4 are initial choices for lossy compression and encoding effort. Transparent PNG input retains its alpha channel. The output is a single WebP. In the local synthetic gradient example a 62,127-byte JPEG became a 1,152-byte WebP. Cropping and resizing also reduced that example's size. Photos with detailed textures will have different results.

## 6 · Map failures to the API contract

[exceptions.py](api/app/core/exceptions.py) defines the failure types. [handlers.py](api/app/core/handlers.py) maps them to safe client responses. [pictures.openapi.json](api/contracts/pictures.openapi.json) documents the file limits. The mapping is ready for the future endpoint.

| HTTP | Code | When to use it |
|---|---|---|
| 413 | PICTURE_TOO_LARGE | File, pixel area or side limit exceeded |
| 415 | UNSUPPORTED_MEDIA_TYPE | Unsupported or mismatched declaration and signature |
| 422 | INVALID_PICTURE_REQUEST | Empty, malformed, truncated or multi-frame image |
| 503 | SERVICE_UNAVAILABLE | Capacity exhausted, child timeout or execution failure |

## 7 · Verify the whole path

- [test_image_processor.py](api/tests/test_image_processor.py) uses synthetic colors to test rotation and the centered crop. It checks embedded GPS and author data, PNG text and transparency, corruption, animation, size boundaries, saturation, timeout recovery and safe errors.
- [checks/storage.py](api/checks/storage.py) now generates a PNG and passes it through the real processor before testing private local files and emulated S3. [test_storage.py](api/tests/test_storage.py) reuses processed output for storage and DAO tests.
- The fresh PostgreSQL run passed all 124 backend tests. Ruff, pip check and both storage checks passed. The unsigned Moto read returned 403. An existing Starlette test-client deprecation warning remains.

Follow [the storage guide](CHECKPOINT_3_3.md) to rerun both checks after updating the two virtual environments. Use a dedicated test database for pytest.

## Next boundary

In 3.5 enforce the total request size and timeout before multipart buffering, authenticate the active member, accept exactly one file and a version, and run this synchronous processor off the event loop. Reserve a generated key only for accepted bytes. Keep database transactions short and store only the processed result. Never pass raw upload bytes directly to the storage adapter.
