# Security Policy

## Supported versions

Security fixes are applied to the latest release and the default branch.

| Version | Supported |
| --- | --- |
| Latest release | Yes |
| `main` | Yes |
| Older releases | No |

## Reporting a vulnerability

Please **do not open a public issue** and do not publish proof-of-concept details before a fix is available.

Use GitHub's [private vulnerability reporting form](https://github.com/MarkMoSwift/OCRHub/security/advisories/new). Include:

- the affected version or commit;
- impact and realistic attack scenario;
- reproduction steps or a minimal proof of concept;
- suggested mitigation, if known.

Reports will be acknowledged as capacity permits. This is a community-maintained personal project, so no response-time or remediation SLA is guaranteed.

## Deployment assumptions

The supported Compose entry point binds Web to loopback, uses invite-only authentication and applies job ownership to files, results, downloads and detailed logs. Use HTTPS and secure cookies when exposing the Web service through a reverse proxy. Protect the data volume and any backups as confidential. The separate upstream PaddleOCR-VL development entry point is localhost-only.

## Scope

Vulnerabilities in this repository's Python or browser code are in scope. Issues that exist only in PaddleOCR, PaddlePaddle, Docker, NVIDIA software, or the upstream container image should also be reported to the relevant upstream project.
