# PrismOCR

Self-hosted CPU OCR for images and scanned PDFs. The Web interface uses the upstream workspace layout for job history, uploads, page text, TXT and ZIP downloads, and owner-only job logs. CPU is selected by default and the GPU choice is disabled. PrismOCR is derived from [PaddleOCR-VL Local Web UI](https://github.com/egore4606/paddle-ocr-ui). OCRHub modifications are distributed under [Apache License 2.0](LICENSE). The [upstream MIT license and copyright notice](LICENSES/MIT.txt) are included with the repository and application images.

## Start locally

```sh
docker compose up -d --build --wait
docker compose exec web python -m server.prismocr init-admin
```

Open `http://127.0.0.1:8080/`. Set `PRISMOCR_PORT` to change the loopback port. For a deployment configured with `PRISMOCR_BASE_PATH=/example/ocr`, forward that complete prefix without rewriting it. Enable `PRISMOCR_SECURE_COOKIE=1` when an HTTPS reverse proxy is in use.

### Platform support

OCRHub v2.1.0 has been tested on Linux amd64, including a VPS with 2 vCPUs and about 2 GiB of RAM. The prebuilt release images target Linux amd64. Future testing will cover native Linux ARM64, including Raspberry Pi, using the web app in an Android browser, and running OCR locally on Android. Platform support will be documented once those tests are complete.

### Optional HTTPS and URL prefix

For a proxy on the same host, keep the Web service bound to loopback. To deploy under a prefix, set PRISMOCR_BASE_PATH before startup and forward the whole path unchanged. In your Compose environment file:

```dotenv
PRISMOCR_BASE_PATH=/example/ocr
PRISMOCR_SECURE_COOKIE=1
```

A Caddy example for a DNS name you control:

```caddyfile
ocr.example.com {
    @ocr path /example/ocr /example/ocr/*
    handle @ocr {
        reverse_proxy 127.0.0.1:8080
    }
    handle {
        respond 404
    }
}
```

Open https://ocr.example.com/example/ocr/. For HTTPS at the root, leave PRISMOCR_BASE_PATH empty and place reverse_proxy directly in the site block. For local HTTP development, leave PRISMOCR_SECURE_COOKIE unset.

## Invite users

Sign in as the administrator and open **Administration**. Enter the intended login to create a code valid for 24 hours. Give the intended user the service URL, login, and code through a private channel. The user selects **Use an invitation**, enters the invited login and code, and chooses a password of 12–256 characters. The administrator can revoke unused invitations and disable or re-enable regular accounts. Disabling a user revokes their sessions. Re-enabling restores login eligibility and preserves job ownership.

The administration panel shows account status, counts for retained jobs and files, and failure categories. Users can read or delete their own jobs.

## Paste images

Copy a PNG or JPEG image or take a screenshot. On the **Upload** page, click **Paste image** or press **Ctrl+V** (**⌘V** on macOS). The image appears in the pending file list. Select **Start OCR** to upload it with the other selected files.

Use the sun or moon button in the header to choose **Day**, **Night**, or **Auto**. Auto follows your system appearance. The choice is saved in your browser for this deployment URL.

When OCR finishes, **Preview** opens the first result. Use **Copy text** to copy the displayed plain text. **Include page numbers** is off by default and adds page labels to the preview and copied text when checked.

## Runtime and storage

External scripts can submit OCR jobs and download results using an account-owned API key. See the [OCR API guide](docs/OCR-API.md) for the contract and examples.

For a scanned PDF with an available text layer export, **Outputs & Preview** provides a separate **Searchable PDF** download. Text and ZIP are available as usual. The export preserves page artwork, skips pages that already have selectable text, and is omitted for interactive or annotated PDFs and results above 20 MiB. Existing jobs can be submitted again to generate this export.

The non-root Web container keeps SQLite, session state, inputs, and results in its data volume. The separate CPU Worker uses a private Unix socket and has no network access or public port. It uses Poppler for PDF rasterization and PP-OCRv5 mobile over ONNX Runtime. The build downloads two versioned weights and verifies their SHA-256 values. The first build requires network access to public image, package, and model sources. Runtime OCR works offline once the images and model weights are present.

The default release limits are five PNG, JPEG, or PDF files per job, 20 MiB total, and 10 pages. Single-frame PNG and JPEG uploads can contain up to 16 million pixels. Before recognition, the worker preserves the aspect ratio, shrinks images with a long edge above 2,000 pixels, and applies stored orientation. PDF rendering is limited to 4 million pixels per page. The worker runs one job at a time with two CPU threads. Original files and job results are purged seven days after completion or failure. An owner can delete a job earlier.

Before upgrading, take an offline backup and record the old image IDs. An in-place upgrade from v2.0.0 keeps existing accounts, jobs, and results. To roll back, stop Web, use the old image to restore the pre-upgrade snapshot, and restart that release with the same deletion ledger. The snapshot contains the account and job state at the time of the backup.

For a consistent backup, stop the Web container first. Use the same Compose project for backup and restoration and keep its deletion-ledger volume across restores.

```sh
docker compose stop web
docker compose run --rm --no-deps -v ./backups:/backups web python -m server.snapshot backup /backups/snapshot
docker compose up -d --wait web
```

The backup directory must already exist and be writable by UID 10001. To restore, stop Web and use the same command with `restore /backups/snapshot`. A restore invalidates old sessions and unused invitations, reapplies the deletion ledger, and discards results beyond retention. API keys are excluded from backups and must be reissued after restoration. If restoration is interrupted, keep Web stopped and rerun the restore using the same trusted snapshot. Protect and expire exported backups according to your document retention policy.

For diagnosis, `docker compose logs web worker` shows technical status. The HTTP liveness and readiness paths are `/live` and `/ready`, under the configured prefix.

## Runtime attribution

The [Docker Official Python image](https://hub.docker.com/_/python) contains Python and Debian components with their individual licensing terms. [RapidOCR](https://pypi.org/project/rapidocr/) and the [PaddleOCR-derived model weights](https://github.com/RapidAI/RapidOCR/blob/main/python/MODEL_LICENSES.md) are Apache-2.0. [ONNX Runtime](https://github.com/microsoft/onnxruntime/blob/main/LICENSE) is MIT. Debian Poppler package notices are present in the Worker image under `/usr/share/doc`.
