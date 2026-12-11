# Changelog

All notable changes to this project are documented here. The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and versions follow [Semantic Versioning](https://semver.org/).

## [2.1.0]

### Added

- Versioned OCR API with account-owned, scoped, expiring, and revocable API keys.
- Download an eligible scanned PDF with a searchable OCR text layer.
- Paste PNG and JPEG images into the Upload page by button or keyboard shortcut.
- Choose Day, Night, or Auto from the header. Auto follows the system appearance.
- Open the first result after OCR completes. Copy plain text from Preview and optionally include page labels.

### Changed

- Accept single-frame JPEG and PNG images up to 16 million pixels and automatically resize their long edge to 2,000 pixels for OCR.
- Give the Model and Device controls matching card heights.
- Make the application title the largest heading in the workspace.

## [2.0.0]

### Added

- Invitation-only regular accounts with one-time redemption, administrator-managed access, and retained usage counts.
- SQLite schema upgrade for invitations while preserving existing accounts and job ownership.

### Changed

- Adapted the upstream workspace to the authenticated CPU deployment for uploads, previews, downloads, and job logs.

- Raised the minimum supported Python version to 3.11 (dropping EOL Python 3.10).
- Updated runtime and development dependencies (`fastapi`, `uvicorn`, `python-multipart`, `httpx2`, `pytest`, and `ruff`).

## [1.1.0] - 2026-07-11

### Added

- Automated tests, linting, dependency review, release notes, and repository maintenance workflows.
- Multilingual project documentation and community contribution files.

### Changed

- Updated `python-multipart` to a secure release.
- Hardened job identifier validation and Docker error responses.

## [1.0.0] - 2026-02-03

### Added

- Local FastAPI web interface for PaddleOCR-VL.
- PDF and image uploads, background processing, live logs, result previews, and ZIP downloads.
- CPU and NVIDIA GPU execution modes.

[2.1.0]: https://github.com/MarkMoSwift/OCRHub/compare/v2.0.0...v2.1.0
[2.0.0]: https://github.com/MarkMoSwift/OCRHub/releases/tag/v2.0.0
[1.1.0]: https://github.com/egore4606/paddle-ocr-ui/compare/v1.0.0...v1.1.0
[1.0.0]: https://github.com/egore4606/paddle-ocr-ui/releases/tag/v1.0.0
