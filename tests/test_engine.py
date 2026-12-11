import pytest
from PIL import Image

from server.engine import open_image


def test_large_phone_photo_is_resized_and_rotated(tmp_path):
    path = tmp_path / "phone.jpg"
    image = Image.new("RGB", (4080, 3072), "white")
    exif = image.getexif()
    exif[274] = 6
    image.save(path, exif=exif)

    assert open_image(path, "JPEG").size == (1506, 2000)


def test_png_resize_preserves_small_images_and_the_pdf_budget(tmp_path):
    path = tmp_path / "page.png"
    Image.new("RGB", (2400, 1800), "white").save(path)
    assert open_image(path, "PNG").size == (2000, 1500)
    with pytest.raises(ValueError, match="Image exceeds limits"):
        open_image(path)

    Image.new("RGB", (640, 480), "white").save(path)
    assert open_image(path, "PNG").size == (640, 480)


def test_image_above_decode_budget_is_rejected(tmp_path):
    path = tmp_path / "large.png"
    Image.new("1", (4001, 4000)).save(path)

    with pytest.raises(ValueError, match="Image exceeds limits"):
        open_image(path, "PNG")
