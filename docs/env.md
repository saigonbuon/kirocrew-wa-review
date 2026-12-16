# Environment measurements

Measured on 2026-12-16 on the development machine (Windows 11). Every line is the
result of a command.

## Gateway

| Item | Value | Command |
|---|---|---|
| Version | `0.16.0-rc.3`, edition `oss` | `GET http://127.0.0.1:5476/api/health`, `kirocrew --version` |
| App commands | `install import list enable update config disable mcp uninstall info dev startup init` | `kirocrew app --help` |

`app update` exists on this version but is marked "not on native Windows". On
Windows, reinstall with `uninstall` then `install`. Enabling a third-party app from
the command line is blocked by policy. Enable it from **Apps**, then **Library**.

## Manifest shape of working external apps

Read from `~/.kiro/crew/apps/*/app.json`:

| Field | Value in use | Note |
|---|---|---|
| `ui.entry` | `index.mjs` or `dist/index.mjs` | relative to `ui/` |
| `ui.pages[].route` | `/apps/<name>` | 18 of 19 apps |
| icon | `iconUrl: "icon.svg"` on the page, `iconPath: "ui/icon.svg"` at the root | |
| `minKiroCrewVersion` | `0.13.0` to `0.14.0` in the sample apps | |
| `platform.os` | must include `windows` | |
| `permissions.api` | `=/api/chat`, `/api/chat/*`, `/api/chat/slots`, `/api/chat/slots/*`, `/api/approvals`, `/api/approvals/*` | `=` means an exact path |

`/api/file-read` passes paths that start with `~` or are absolute to its validator
unchanged (`dashboard/file_api/editor.py`). The host `MarkdownRenderer` takes a
`content` prop (read from the dashboard bundle).

## Tools

| Tool | State |
|---|---|
| aws | 2.32.8 |
| gh, git, node 22.18.0, python 3.13.7, uv, cdk, terraform | present |
| checkov | 3.4.15, installed with `uv tool install checkov==3.4.15 --python 3.13` |
| prowler | not installed. 5.55.0 requires Python `>=3.10,<3.14` |

The `checkov.cmd` shim that uv writes failed with `ModuleNotFoundError`. Running
`python -m checkov.main` with the tool's own venv works, so `iac_scan.py` calls that
venv directly.

## Prowler and Well-Architected

`prowler/compliance/aws` in 5.55.0 has two Well-Architected files only:
`aws_well_architected_framework_reliability_pillar_aws.json` and
`aws_well_architected_framework_security_pillar_aws.json`.

## AWS CLI pagination

18 of the 30 operations in the `CALLS` table have a paginator in the botocore data
bundled with AWS CLI 2.32.8 (`paginators-1.json`). Only those get `--max-items`.

## Resource use

- Checkov on the IaC fixture: about 7 seconds, free RAM dropped by at most 46 MB.
- PDF from HTML with headless Edge: 2 seconds for a 3-page report.
- The host had 0.9 to 2.8 GB of free RAM during development, so no Prowler run.
