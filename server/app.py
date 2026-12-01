"""The conventional ASGI entry point for PrismOCR."""

from .prismocr import create_app

app = create_app()
