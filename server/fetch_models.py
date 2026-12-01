"""Download the two P0-verified weights at image build time."""

from pathlib import Path
from urllib.request import urlopen

from .engine import MODEL_HASHES, models

SOURCE = "https://www.modelscope.cn/models/RapidAI/RapidOCR/resolve/v3.10.0/onnx/PP-OCRv5"


def fetch():
    directory = Path("/opt/prismocr-models")
    directory.mkdir()
    for name, stage in zip(MODEL_HASHES, ("det", "rec"), strict=True):
        with urlopen(f"{SOURCE}/{stage}/{name}", timeout=60) as response:
            payload = response.read(25 * 1024 * 1024 + 1)
        if len(payload) > 25 * 1024 * 1024:
            raise ValueError("Model exceeds expected size")
        (directory / name).write_bytes(payload)
    models()


if __name__ == "__main__":
    fetch()
