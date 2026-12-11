"""CPU-only image and scanned PDF processing inside the worker."""

import hashlib
import json
import math
import os
import re
import subprocess
import sys
import tempfile
from contextlib import suppress
from pathlib import Path

from PIL import Image, ImageOps

MAX_PAGES = 10
MAX_PIXELS = 4_000_000
MAX_IMAGE_INPUT_PIXELS = 16_000_000
MAX_IMAGE_SIDE = 2000
MAX_BYTES = 20 * 1024 * 1024
MODEL_HASHES = {
    "ch_PP-OCRv5_det_mobile.onnx": "4d97c44a20d30a81aad087d6a396b08f786c4635742afc391f6621f5c6ae78ae",
    "ch_PP-OCRv5_rec_mobile.onnx": "5825fc7ebf84ae7a412be049820b4d86d77620f204a041697b0494669b1742c5",
}


def models():
    directory = Path(os.environ.get("PRISMOCR_MODELS", "/opt/prismocr-models"))
    for name, expected in MODEL_HASHES.items():
        path = directory / name
        with path.open("rb") as stream:
            if hashlib.file_digest(stream, "sha256").hexdigest() != expected:
                raise ValueError("OCR model checksum mismatch")
    return directory


def open_image(path, expected=None):
    with Image.open(path) as image:
        if expected and image.format != expected:
            raise ValueError("Unexpected image format")
        max_pixels = MAX_IMAGE_INPUT_PIXELS if expected else MAX_PIXELS
        if image.width * image.height > max_pixels or getattr(image, "n_frames", 1) != 1:
            raise ValueError("Image exceeds limits")
        if expected:
            image.thumbnail((MAX_IMAGE_SIDE, MAX_IMAGE_SIDE), Image.Resampling.LANCZOS)
            ImageOps.exif_transpose(image, in_place=True)
        return image.convert("RGB")


def pdf_images(path: Path, scratch: Path, available_pages: int):
    reply = subprocess.run(["pdfinfo", str(path)], capture_output=True, check=True, timeout=8, text=True)
    raw_count = re.search(r"^Pages:\s+(\d+)$", reply.stdout, re.MULTILINE)
    count = int(raw_count.group(1)) if raw_count else 0
    if not 1 <= count <= available_pages:
        raise ValueError("PDF has too many pages or cannot be read")
    info = subprocess.run(
        ["pdfinfo", "-f", "1", "-l", str(count), "-box", str(path)],
        capture_output=True,
        check=True,
        timeout=8,
        text=True,
    )
    sizes = re.findall(r"^Page\s+\d+\s+size:\s+([\d.]+) x ([\d.]+) pts", info.stdout, re.MULTILINE)
    if len(sizes) != count or any(
        math.ceil(float(w) * 150 / 72) * math.ceil(float(h) * 150 / 72) > MAX_PIXELS for w, h in sizes
    ):
        raise ValueError("PDF page exceeds the pixel limit")
    prefix = scratch / "page"
    image_path = prefix.with_suffix(".png")
    for page in range(1, count + 1):
        subprocess.run(
            ["pdftoppm", "-r", "150", "-f", str(page), "-l", str(page), "-singlefile", "-png", str(path), str(prefix)],
            capture_output=True,
            check=True,
            timeout=15,
        )
        yield open_image(image_path)
        image_path.unlink()


def recognize(path, extension, max_pages, searchable_path=None):
    import cv2
    import numpy as np
    from rapidocr import EngineType, LangDet, LangRec, ModelType, OCRVersion, RapidOCR

    cv2.setNumThreads(1)
    directory = models()
    params = {
        "Global.use_cls": False,
        "EngineConfig.onnxruntime.intra_op_num_threads": 2,
        "EngineConfig.onnxruntime.inter_op_num_threads": 1,
    }
    for stage, language in (("Det", LangDet.CH), ("Rec", LangRec.CH)):
        params.update(
            {
                f"{stage}.ocr_version": OCRVersion.PPOCRV5,
                f"{stage}.lang_type": language,
                f"{stage}.model_type": ModelType.MOBILE,
                f"{stage}.engine_type": EngineType.ONNXRUNTIME,
                f"{stage}.model_path": str(directory / f"ch_PP-OCRv5_{stage.lower()}_mobile.onnx"),
            }
        )
    engine = RapidOCR(params=params)
    with tempfile.TemporaryDirectory() as folder:
        images = (
            pdf_images(path, Path(folder), max_pages)
            if extension == ".pdf"
            else (open_image(path, "PNG" if extension == ".png" else "JPEG"),)
        )
        pages = []
        observations = []
        for image in images:
            result = engine(cv2.cvtColor(np.asarray(image), cv2.COLOR_RGB2BGR), use_cls=False)
            text = "\n".join(result.txts or ())
            if len(text) > 100_000:
                raise ValueError("OCR result exceeds the output limit")
            pages.append(text)
            if searchable_path is not None:
                boxes = result.boxes if result.boxes is not None else ()
                observations.append((image.size, list(zip(result.txts or (), boxes, strict=True))))
        if searchable_path is not None:
            checkpoint = searchable_path.with_suffix(".json.tmp")
            checkpoint.write_text(json.dumps(pages, ensure_ascii=False), encoding="utf-8")
            checkpoint.replace(searchable_path.with_suffix(".json"))
            from pypdf.errors import PyPdfError

            from .searchable_pdf import write_searchable_pdf

            # The optional export must not invalidate text already recognized.
            with suppress(OSError, ValueError, PyPdfError):
                write_searchable_pdf(path, searchable_path, observations)
        return pages


if __name__ == "__main__":
    export = Path(sys.argv[4]) if len(sys.argv) > 4 else None
    print(json.dumps(recognize(Path(sys.argv[1]), sys.argv[2], int(sys.argv[3]), export), ensure_ascii=False))
