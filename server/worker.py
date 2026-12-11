"""Private OCR worker exposed only over the Compose Unix socket."""

import asyncio
import base64
import json
import os
import signal
import sys
import tempfile
from contextlib import suppress
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request

from .engine import MAX_BYTES, MAX_PAGES, models

app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
slot = asyncio.Lock()


@app.get("/ready")
def ready():
    try:
        models()
    except (OSError, ValueError):
        raise HTTPException(503, "Models unavailable") from None
    return {"ready": True}


@app.post("/recognize")
async def recognize(request: Request, extension: str, pages: int, seconds: float):
    if extension not in {".pdf", ".png", ".jpg", ".jpeg"} or not 1 <= pages <= MAX_PAGES or not 1 <= seconds <= 85:
        raise HTTPException(400, "Unsupported input")
    async with slot:
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / f"input{extension}"
            searchable = Path(folder) / "searchable.pdf"
            completed = searchable.with_suffix(".json")
            total = 0
            with path.open("wb") as stream:
                async for chunk in request.stream():
                    total += len(chunk)
                    if total > MAX_BYTES:
                        raise HTTPException(413, "Input exceeds limit")
                    stream.write(chunk)
            process = await asyncio.create_subprocess_exec(
                sys.executable,
                "-m",
                "server.engine",
                str(path),
                extension,
                str(pages),
                *([str(searchable)] if extension == ".pdf" else []),
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.DEVNULL,
                start_new_session=True,
            )
            try:
                stdout, _ = await asyncio.wait_for(process.communicate(), seconds)
            except (TimeoutError, asyncio.CancelledError) as error:
                with suppress(ProcessLookupError):
                    os.killpg(process.pid, signal.SIGKILL)
                await process.wait()
                if isinstance(error, asyncio.CancelledError):
                    raise
                if completed.is_file():
                    return {"pages": json.loads(completed.read_bytes())}
                raise HTTPException(504, "Worker deadline exceeded") from None
            if process.returncode:
                if completed.is_file():
                    return {"pages": json.loads(completed.read_bytes())}
                raise HTTPException(422, "The document could not be processed")
            result = {"pages": json.loads(stdout)}
            if searchable.is_file():
                result["searchable_pdf"] = base64.b64encode(searchable.read_bytes()).decode("ascii")
            return result
