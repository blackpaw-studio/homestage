"""Per-app icon uploads: what is accepted, how it is stored, and what never reaches the disk."""

from __future__ import annotations

import io
import stat

import pytest
from PIL import Image, PngImagePlugin

from director.app_icons.image import BadIcon
from director.app_icons.uploads import MAX_SIDE, MAX_UPLOAD_BYTES, MIN_SIDE, IconUploads, process_upload

BUNDLE = "com.example.player"


def encode(fmt: str, size: tuple[int, int] = (256, 256), color=(30, 120, 220), **kw) -> bytes:
    out = io.BytesIO()
    Image.new("RGB", size, color).save(out, fmt, **kw)
    return out.getvalue()


@pytest.fixture
def uploads(tmp_path) -> IconUploads:
    return IconUploads(tmp_path / "uploads")


@pytest.mark.parametrize("fmt", ["PNG", "JPEG"])
def test_png_and_jpeg_are_stored_as_a_512_png(uploads, tmp_path, fmt):
    uploads.save(BUNDLE, encode(fmt))
    path = tmp_path / "uploads/com.example.player.png"
    stored = Image.open(path)
    assert stored.format == "PNG" and stored.size == (512, 512)
    assert uploads.load(BUNDLE).size == (512, 512) and uploads.has(BUNDLE)
    assert uploads.png(BUNDLE) == path.read_bytes()


def test_the_directory_is_owner_only_and_no_temp_file_is_left(uploads, tmp_path):
    uploads.save(BUNDLE, encode("PNG"))
    folder = tmp_path / "uploads"
    assert stat.S_IMODE(folder.stat().st_mode) == 0o700
    assert [p.name for p in folder.iterdir()] == ["com.example.player.png"]


def test_a_non_square_image_is_centre_cropped(uploads):
    image = Image.new("RGB", (300, 100), (200, 20, 20))
    image.paste((20, 200, 20), (100, 0, 200, 100))
    out = io.BytesIO()
    image.save(out, "PNG")
    uploads.save(BUNDLE, out.getvalue())
    r, g, _ = uploads.load(BUNDLE).getpixel((4, 256))
    assert g > 150 and r < 80


@pytest.mark.parametrize(("body", "code"), [
    (b'<svg xmlns="http://www.w3.org/2000/svg" width="64" height="64"><rect width="64" height="64"/></svg>',
     "unsupported_type"),
    (encode("GIF"), "unsupported_type"),
    (encode("WEBP"), "unsupported_type"),
    (encode("BMP"), "unsupported_type"),
    (b"\x89PNG\r\n\x1a\n" + b"\0" * 40, "bad_image"),
    (encode("PNG")[:200], "bad_image"),  # a truncated body
    (b"", "bad_image"),
    (encode("PNG", (MIN_SIDE - 1, 200)), "bad_size"),
    (encode("PNG", (200, MAX_SIDE + 1)), "bad_size"),
    (b"x" * (MAX_UPLOAD_BYTES + 1), "too_large"),
])
def test_bad_uploads_are_refused_and_nothing_is_written(uploads, tmp_path, body, code):
    with pytest.raises(BadIcon) as err:
        uploads.save(BUNDLE, body)
    assert err.value.code == code
    assert not uploads.has(BUNDLE)
    assert not (tmp_path / "uploads").exists() or not list((tmp_path / "uploads").iterdir())


def test_a_decompression_bomb_is_refused_before_decoding(uploads):
    out = io.BytesIO()
    Image.new("1", (20000, 20000)).save(out, "PNG")  # 400 MP of zeros in a few KB
    assert len(out.getvalue()) < MAX_UPLOAD_BYTES
    with pytest.raises(BadIcon) as err:
        uploads.save(BUNDLE, out.getvalue())
    assert err.value.code == "bad_size"


def test_metadata_is_stripped(uploads, tmp_path):
    info = PngImagePlugin.PngInfo()
    info.add_text("Comment", "SENTINEL-METADATA")
    uploads.save(BUNDLE, encode("PNG", pnginfo=info))
    stored = (tmp_path / "uploads/com.example.player.png").read_bytes()
    assert b"SENTINEL" not in stored
    exif = Image.Exif()
    exif[0x010E] = "SENTINEL-EXIF"  # ImageDescription
    uploads.save(BUNDLE, encode("JPEG", exif=exif.tobytes()))
    assert b"SENTINEL" not in (tmp_path / "uploads/com.example.player.png").read_bytes()


def test_a_replacement_overwrites_and_delete_is_idempotent(uploads):
    uploads.save(BUNDLE, encode("PNG", color=(255, 0, 0)))
    uploads.save(BUNDLE, encode("PNG", color=(0, 0, 255)))
    assert uploads.load(BUNDLE).getpixel((256, 256))[2] > 200
    assert uploads.delete(BUNDLE) is True
    assert uploads.delete(BUNDLE) is False
    assert uploads.load(BUNDLE) is None and uploads.png(BUNDLE) is None


@pytest.mark.parametrize("bad", ["../escape", "a/b", "", ".hidden", "..", "a" * 200, "com.example.x\0"])
def test_a_bad_bundle_id_never_becomes_a_path(uploads, tmp_path, bad):
    with pytest.raises(ValueError):
        uploads.save(bad, encode("PNG"))
    assert uploads.load(bad) is None and uploads.png(bad) is None and not uploads.has(bad)
    assert uploads.delete(bad) is False
    assert not (tmp_path / "escape.png").exists()


def test_the_listing_names_every_stored_bundle(uploads):
    uploads.save(BUNDLE, encode("PNG"))
    uploads.save("com.example.other", encode("JPEG"))
    assert uploads.bundles() == frozenset({BUNDLE, "com.example.other"})


def test_store_takes_only_a_processed_icon(uploads):
    with pytest.raises(TypeError):
        uploads.store(BUNDLE, encode("PNG"))  # raw bytes never reach the disk unprocessed
    uploads.store(BUNDLE, process_upload(encode("JPEG")))
    assert uploads.load(BUNDLE).size == (512, 512)
