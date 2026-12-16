# M0: đo môi trường

Đo ngày 2026-12-16 trên máy dev (Windows 11). Mọi dòng dưới đây là kết quả lệnh, không phải suy đoán.

## Gateway

| Mục | Giá trị | Lệnh |
|---|---|---|
| Phiên bản | `0.16.0-rc.3`, edition `oss` | `GET http://127.0.0.1:5476/api/health`, `kirocrew --version` |
| Lệnh app | `install import list enable update config disable mcp uninstall info dev startup init` | `kirocrew app --help` |

`app update` đã có trên bản này, nhưng ghi chú "not on native Windows". Trên Windows vẫn dùng `uninstall` rồi `install`.

## Shape manifest của app external đang chạy

Đọc từ `~/.kiro/crew/apps/*/app.json`:

| Trường | Giá trị đang chạy | Ghi chú |
|---|---|---|
| `ui.entry` | `index.mjs` (app tự viết) hoặc `dist/index.mjs` (app có build) | tương đối với `ui/` |
| `ui.pages[].route` | `/apps/<name>` | 18/19 app dùng dạng này; khác bảng trong skill `kirocrew-app-ship` (đo trên 0.4.1) |
| icon | `iconUrl: "icon.svg"` trong page, `iconPath: "ui/icon.svg"` ở gốc | |
| `minKiroCrewVersion` | app mẫu dùng `0.13.0` đến `0.14.0` | tên trường mới, không phải `minCrewVersion` |
| `platform.os` | phải có `windows` | |
| `permissions.api` | `=/api/chat`, `/api/chat/*`, `/api/chat/slots`, `/api/chat/slots/*`, `/api/approvals`, `/api/approvals/*` | dấu `=` là khớp đúng đường dẫn |

## `/api/file-read`

Handler `dashboard/file_api/editor.py`: đường dẫn bắt đầu bằng `~` hoặc tuyệt đối được chuyển thẳng cho validator. UI đọc dữ liệu review bằng `~/.kiro/crew/workspace/wa-review/...`. Chưa kiểm bằng HTTP vì route cần session dashboard.

## Công cụ trên máy

| Công cụ | Trạng thái |
|---|---|
| aws | 2.32.8 |
| gh | có, đã đăng nhập, scope `repo` |
| git, node 22.18.0, python 3.13.7, uv | có |
| cdk, terraform | có |
| checkov | **chưa cài**. PyPI 3.4.15, `requires_python >=3.10`, Apache-2.0 |
| prowler | **chưa cài**. PyPI 5.55.0, `requires_python <3.14,>=3.10` |
| cfn-guard | chưa cài |

Python 3.13 nằm trong khoảng hỗ trợ của cả checkov và prowler. Cài bằng `uv tool install` để không đụng Python hệ thống.

## Prowler mapping Well-Architected

Thư mục `prowler/compliance/aws` của bản 5.55.0 (phát hành 2026-12-11) chỉ có **2 file** WA:

- `aws_well_architected_framework_reliability_pillar_aws.json`
- `aws_well_architected_framework_security_pillar_aws.json`

Hệ quả: Prowler chỉ là bằng chứng có sẵn mapping cho Security và Reliability. Bốn pillar còn lại (Operational Excellence, Performance Efficiency, Cost Optimization, Sustainability) phải lấy bằng chứng từ API read-only và scanner khác, hoặc để agent map từ check ID.

## Skill `aws-well-architected-review`

- Đường dẫn trong repo: `skills/core-skills/aws-well-architected-review/` (bản plugin ở `plugins/aws-core/skills/...`).
- `SKILL.md` 34.821 byte, kèm thư mục `assets/` và `references/`.
- Repo `aws/agent-toolkit-for-aws`: Apache-2.0, push gần nhất 2026-12-16.

## RAM

Còn khoảng 1,1 GB trống trên 15,7 GB. Không chạy Prowler full scan trên máy này cho tới khi đo được mức RAM nó dùng.

## M2: đo collector (2026-12-16)

- Checkov 3.4.15 cài bằng `uv tool install checkov==3.4.15 --python 3.13`. Shim `checkov.cmd` của uv báo `ModuleNotFoundError`, nhưng `python -m checkov.main` trong venv của tool chạy được. Vì vậy `iac_scan.py` gọi trực tiếp venv đó.
- Phân trang: 18/30 operation trong bảng `CALLS` có paginator trong botocore của AWS CLI 2.32.8. Chỉ các operation đó được thêm `--max-items` (đọc từ `paginators-1.json`).
- Fixture `tests/fixtures/iac-basic`: Checkov ra 25 check fail, 17 check pass (Terraform 19/13, CloudFormation 6/4). Đếm lại bằng PowerShell trên raw output cho đúng số đó.
- Checkov trên fixture: khoảng 7 giây, RAM trống giảm tối đa 46 MB.
- Lúc chạy IaC scan, AWS CLI được thay bằng shim ghi log. Log có 0 dòng, nghĩa là bước này không gọi AWS.
