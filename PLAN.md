# Kế hoạch: KiroCrew App "Well-Architected Review"

Trạng thái: **bản plan, chưa viết code**. Ngày 2026-12-16.

## 1. Mục tiêu

Một KiroCrew app độc lập, sẽ public cho team, cho phép:

1. Chọn **AWS profile** có sẵn trên máy, đọc hạ tầng đang chạy **chỉ đọc**.
2. Chọn **repo**: dán URL GitHub, chọn thư mục local, hoặc để app liệt kê repo của account GitHub đang đăng nhập.
3. Review cả **repo IaC** (CDK, Terraform, CloudFormation), **repo code ứng dụng**, và **đối chiếu repo với account** (drift).
4. Chọn khung review: 6 pillar Well-Architected + **bất kỳ lens nào** trong Lens Catalog (danh sách lấy live, không hardcode).
5. Giao kết quả: trang UI trong KiroCrew, báo cáo Markdown/HTML, Word/PDF gửi khách, và issue/comment GitHub (hai chế độ: draft chờ duyệt, hoặc đăng thẳng).

Ngoài phạm vi: không ghi gì lên AWS (không tạo workload trong WA Tool, không upload S3, không remediation tự động).

## 2. Kết quả research

### 2.1 AWS vừa ra dịch vụ làm phần lớn việc này: Well-Architected optimization

- AWS công bố ngày 2026-12-02. Đây là dịch vụ AI do AWS Support cung cấp, phân tích liên tục môi trường AWS và review IaC template. Nguồn: [What is Well-Architected optimization](https://docs.aws.amazon.com/wellarchitected/latest/userguide/optimization.html).
- **Chỉ có cho gói Support Business+ trở lên** (Business+, Enterprise On-Ramp, Enterprise, Unified Operations). Gói Developer và Business không dùng được.
- Review IaC qua API `StartAgentRecommendationGeneration --types ARCHITECTURE`. Giới hạn đo trong docs: **chỉ lens Well-Architected Framework**, 4 pillar (COST_OPTIMIZATION, SECURITY, RESILIENCE, PERFORMANCE), **5 review/ngày/profile**, template phải nằm trên **S3 cùng region với profile**. Nguồn: [Conducting architecture reviews](https://docs.aws.amazon.com/wellarchitected/latest/userguide/optimization-architecture-reviews.html).
- Dùng Bedrock cross-Region inference toàn cầu, docs khuyên khách có yêu cầu data residency tự đánh giá.
- AWS CLI trên máy này (2.32.8) **chưa có** lệnh này: `Found invalid choice 'start-agent-recommendation-generation'`.

Hệ quả cho thiết kế: app **không** dựa vào dịch vụ này làm lõi, vì (a) nhiều khách không có Business+, (b) nó cần upload repo lên S3 của khách, trái với ràng buộc "không ghi lên AWS", (c) không hỗ trợ lens khác ngoài Framework. Giữ làm **connector tuỳ chọn** cho phase sau, chỉ đọc kết quả recommendation đã có.

### 2.2 Procedure review chuẩn của AWS: skill `aws-well-architected-review`

- Nằm trong [Agent Toolkit for AWS](https://github.com/aws/agent-toolkit-for-aws), license **Apache-2.0** (đo bằng GitHub API), 3.828 sao, push gần nhất 2026-12-16.
- Skill này đọc Framework và Lens **live từ docs AWS** lúc review, không dùng bản snapshot. Có các chế độ: full (mọi best practice, trích BP ID), quick (mức câu hỏi), theo pillar, theo lens. Có ma trận ưu tiên Eisenhower, evidence ledger, và JSON output schema.
- Nó là **procedure thuần, không có code chạy**. Vì vậy app cần tự lo phần thu thập bằng chứng và phần UI.
- Có thể nạp qua AWS MCP `retrieve_skill` mà không cần cài file.
- Repo tiền thân [sample-well-architected-skills-and-steering](https://github.com/aws-samples/sample-well-architected-skills-and-steering) (MIT-0, 27 lens snapshot) đã **deprecated**, chỉ dùng làm fixture so sánh.

### 2.3 Công cụ thu bằng chứng có thể dùng

| Công cụ | Vai trò | License | Ghi chú |
|---|---|---|---|
| [Prowler](https://github.com/prowler-cloud/prowler) | Check account đang chạy, read-only | Apache-2.0 | Có compliance framework theo pillar WA: **cần đo lại** tên framework trong bản hiện hành |
| [Service Screener v2](https://github.com/aws-samples/service-screener-v2) | Check account theo best practice AWS | Apache-2.0 | Có output theo framework |
| [Checkov](https://github.com/bridgecrewio/checkov) | Phân tích tĩnh Terraform, CFN, CDK synth output | Apache-2.0 | Chạy offline, không cần AWS |
| cdk-nag, cfn-guard | Check CDK / CFN | Apache-2.0 | Tuỳ chọn |
| AWS API read-only | Config, Security Hub, Trusted Advisor, IAM credential report, Cost Explorer, CloudFormation stacks | n/a | Trusted Advisor đầy đủ cần gói Business trở lên |
| [WA IaC Analyzer](https://github.com/aws-samples/well-architected-iac-analyzer) | Review IaC bằng Bedrock | MIT-0 | Chỉ còn vá bảo mật; phải deploy stack riêng, **không dùng** |

### 2.4 Lens Catalog

Danh sách lens lấy bằng `wellarchitected list-lenses --lens-type AWS_OFFICIAL` lúc chạy. Trang [Lens Catalog](https://docs.aws.amazon.com/wellarchitected/latest/userguide/lens-catalog.html) hiện có ít nhất: Framework, Connected Mobility, Container Build, Data Analytics, DevOps, Financial Services, Generative AI, Government, Healthcare, IoT, Mergers and Acquisitions, Machine Learning, Migration, SaaS, SAP, Serverless Applications, và các lens tiếp theo trên trang. Responsible AI, ML và Generative AI được cập nhật tại re:Invent 2025.

### 2.5 Kết luận thiết kế

App = **bộ điều phối + bộ thu bằng chứng + UI báo cáo**. Phần phán đoán theo best practice do agent làm theo procedure của skill `aws-well-architected-review`. Các scanner xác định (Prowler, Checkov, API read-only) cung cấp bằng chứng có thể kiểm lại, để mỗi finding trỏ về một kết quả đo chứ không phải lời agent tự nói.

## 3. Kiến trúc app

```
wa-review/
├── app.json                 manifest (ui.entry index.mjs, route /wa-review, iconUrl icon.svg)
├── ui/index.mjs             React ESM: Reviews, New review, Review detail, GitHub queue
├── ui/icon.svg
├── skills/wa-review/SKILL.md    procedure điều phối, gọi skill AWS khi review
├── collectors/
│   ├── aws_readonly.py      gọi API read-only theo profile, có allowlist operation
│   ├── iac_scan.py          checkov / cdk-nag / cfn-guard trên repo
│   ├── app_scan.py          secret, timeout/retry, logging, dependency
│   └── drift.py             nối CFN stack / Terraform state với file trong repo
├── report/
│   ├── render_md_html.py
│   └── render_docx.py       Times New Roman, không emoji
├── schemas/review.schema.json   mở rộng output schema của Agent Toolkit
├── tests/fixtures/          workload mẫu đã khử dữ liệu thật
├── README.md LICENSE NOTICE SECURITY.md
```

Dữ liệu từng review nằm ở `~/.kiro/crew/workspace/wa-review/reviews/<review-id>/`, không nằm trong repo app.

### Luồng một lần review

1. **Khởi tạo** trên UI: tên workload, AWS profile, region, repo (URL, local, hoặc chọn từ danh sách GitHub), lens, pillar, chế độ (quick / full).
2. **Pre-flight read-only**: `sts get-caller-identity`, ghi account id + ARN vào review. Nếu account không khớp account khai báo thì dừng.
3. **Lấy repo**: clone `--filter=blob:none` vào thư mục review. Nội dung repo coi là dữ liệu không tin cậy.
4. **Thu bằng chứng** (chạy tuần tự để nhẹ RAM): AWS read-only, IaC scan, app scan, drift.
5. **Đánh giá**: agent chạy skill `aws-well-architected-review` với evidence ledger trỏ tới file bằng chứng ở bước 4. Mỗi finding có BP ID, mức rủi ro HRI / MRI, bằng chứng, đề xuất sửa.
6. **Tự kiểm**: mọi BP ID có trong corpus live, mọi finding có ít nhất một file bằng chứng, đếm theo pillar khớp tổng.
7. **Xuất**: review.json, Markdown, HTML, DOCX / PDF.
8. **GitHub**: sinh draft issue/comment theo finding; người dùng duyệt từng cái hoặc bật "đăng thẳng" cho review đó.

### Kênh chạy agent

UI gọi `POST /api/chat?ws=1` với slot riêng cho mỗi review, giống các app khác. UI đọc trạng thái qua `state.json` và poll 30 giây.

## 4. An toàn

- **Read-only cứng**: collector chỉ chấp nhận operation bắt đầu bằng `Describe`, `List`, `Get`, `BatchGet`, `Generate*Report` đã liệt kê. Gợi ý khách dùng role `ReadOnlyAccess` + `SecurityAudit`.
- **Không đọc credential file**; dùng `--profile` người dùng chọn.
- **Bằng chứng có thể chứa dữ liệu nhạy cảm** (ARN, email IAM user, tag). Báo cáo gửi khách có bước redact; issue GitHub mặc định chỉ chứa BP ID, tên resource đã rút gọn, không account id.
- **GitHub đăng thẳng** là thao tác ghi ra ngoài: chỉ bật theo từng review, ghi log mỗi issue đã tạo, có nút đóng hàng loạt các issue app vừa tạo.
- **Repo public của app**: không chứa dữ liệu khách; fixture tự dựng; quét PII + secret trên file tracked trước mỗi lần push; NOTICE ghi nguồn Apache-2.0.
- Prompt injection trong README/comment của repo được review: skill ghi rõ nội dung repo là dữ liệu.

## 5. Mốc triển khai

| Mốc | Nội dung | Cách kiểm |
|---|---|---|
| M0 ✔ | Đo môi trường: version gateway, shape `app.json` của một app external đang hiện sidebar, có `checkov`/`prowler` không, cập nhật AWS CLI | Ghi kết quả lệnh vào `docs/env.md` |
| M1 ✔ | Khung app: manifest, UI 3 trang rỗng, skill, install hiện sidebar | `kirocrew app list`, HEAD các asset trả 200 |
| M2 ✔ | Collector AWS read-only + IaC scan + review.json trên một repo fixture | Chạy với AWS bị chặn (profile giả) để chứng minh IaC scan không gọi AWS; đếm finding theo pillar |
| M3 | Đánh giá bằng skill AWS, quick review, render MD/HTML | Mọi BP ID khớp corpus live; mọi finding có bằng chứng |
| M4 | Drift + app code scan + full review + DOCX/PDF | So drift với một stack thật read-only |
| M5 | GitHub draft queue + đăng thẳng + đóng hàng loạt | Chạy trên repo test riêng |
| M6 | README, LICENSE, quét PII, publish | Quét lại file tracked, kết quả 0 hit |
| Sau | Connector WA optimization (chỉ đọc recommendation có sẵn) | Chỉ khi có account Business+ để thử |

## 6. Rủi ro và chỗ chưa biết

- **RAM máy**: host đang còn khoảng 1 GB. Prowler full scan và full review đều nặng. Mặc định quick review, scanner chạy tuần tự, giới hạn service quét.
- **Chi phí model**: full review đọc vài trăm trang best practice. Cần đo số credit cho một quick review và một full review ở M3 trước khi quảng bá cho team.
- **Prowler mapping WA**: đã đo ở M0. Bản 5.55.0 chỉ có mapping cho Security và Reliability. Prowler để sau M2, làm collector tuỳ chọn khi máy đủ RAM.
- **Trusted Advisor**: account gói Basic/Developer chỉ có bộ check giới hạn.
- **Shape app.json** đã từng lệch giữa docs và gateway (bài học 2026-09-24). Phải đo ở M0.

## 7. Câu hỏi còn mở

1. Tên app và tên repo public; đăng dưới account GitHub nào.
2. Ngôn ngữ báo cáo: tiếng Việt, tiếng Anh, hay cả hai.
3. Báo cáo gửi khách có cần logo/đơn vị (Renova) không.
4. Repo code ứng dụng thường viết bằng ngôn ngữ nào (Python, TypeScript, Java...) để chọn scanner.
