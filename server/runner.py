"""Bridge owned SQLite work to the isolated OCR worker."""

import asyncio
import base64
import logging
import time
import zipfile

import httpx

from .engine import MAX_BYTES, MAX_PAGES

log = logging.getLogger(__name__)


class InvalidDocument(Exception):
    pass


async def process(store, worker, job):
    job_id, attempt = job["id"], job["attempt"]
    folder = store.files / job_id
    results = folder / f"attempt-{attempt}"
    results.mkdir(mode=0o700)
    remaining = MAX_PAGES
    with store.connection() as db:
        inputs = db.execute("SELECT * FROM inputs WHERE job_id=? ORDER BY slot", (job_id,)).fetchall()
    deadline = asyncio.get_running_loop().time() + 90
    async with asyncio.timeout_at(deadline):
        for item in inputs:

            async def chunks(slot=item["slot"]):
                with (folder / f"input-{slot}").open("rb") as stream:
                    while data := stream.read(128 * 1024):
                        yield data

            seconds = min(85, deadline - asyncio.get_running_loop().time())
            if seconds < 1:
                raise TimeoutError
            response = await worker.post(
                "/recognize",
                params={"extension": item["suffix"], "pages": remaining, "seconds": seconds},
                content=chunks(),
            )
            if response.status_code == 504:
                raise TimeoutError
            if response.status_code in (400, 413, 422):
                raise InvalidDocument
            response.raise_for_status()
            recognized = response.json()
            pages = recognized["pages"]
            if (
                not isinstance(pages, list)
                or not 1 <= len(pages) <= remaining
                or any(not isinstance(page, str) or len(page) > 100_000 for page in pages)
            ):
                raise InvalidDocument
            remaining -= len(pages)
            (results / f"{item['slot']}.txt").write_text(
                "\n\n".join(f"--- Page {index} ---\n{page}" for index, page in enumerate(pages, 1)) + "\n",
                encoding="utf-8",
            )
            encoded = recognized.get("searchable_pdf")
            if item["suffix"] == ".pdf" and isinstance(encoded, str) and len(encoded) <= 4 * ((MAX_BYTES + 2) // 3):
                try:
                    pdf = base64.b64decode(encoded, validate=True)
                except ValueError:
                    pdf = b""
                if len(pdf) <= MAX_BYTES and pdf.startswith(b"%PDF-"):
                    (results / f"{item['slot']}.pdf").write_bytes(pdf)
            with (results / "job.log").open("a", encoding="utf-8") as events:
                events.write(f"Input {item['slot'] + 1}: recognized {len(pages)} pages\n")
    with zipfile.ZipFile(results / "results.zip", "w", zipfile.ZIP_DEFLATED) as archive:
        for item in inputs:
            archive.write(results / f"{item['slot']}.txt", f"{item['slot'] + 1}-{item['name']}.txt")
    store.finish(job_id, attempt)


async def run(store, worker):
    last_cleanup = 0.0
    while True:
        try:
            if time.monotonic() - last_cleanup > 30:
                store.purge()
                last_cleanup = time.monotonic()
            job = store.claim()
            if job is not None:
                try:
                    await process(store, worker, job)
                except InvalidDocument:
                    store.finish(
                        job["id"], job["attempt"], "The document could not be processed within the input limits"
                    )
                except TimeoutError:
                    store.finish(job["id"], job["attempt"], "OCR timed out")
                except (httpx.HTTPError, OSError):
                    log.warning("OCR attempt interrupted", exc_info=True)
                continue
        except Exception:
            log.exception("OCR dispatcher iteration failed")
        await asyncio.sleep(0.4)
