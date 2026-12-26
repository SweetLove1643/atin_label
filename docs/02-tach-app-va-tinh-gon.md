# 02. Phase 1: Tách thành app riêng và tinh gọn

## 2.1 Danh tính app
- Một nguồn cấu hình: tên, logo, mô tả. Thay ở tiêu đề trang, header, đăng nhập, About.
- **Không đổi tên package và thư mục nội bộ** (`cvat/`, `cvat-ui/`, bảng DB): không ai nhìn thấy, mà dễ gây lỗi.
- Trang About ghi "dựa trên CVAT, giấy phép MIT".

## 2.2 Chạy song song an toàn với CVAT

| Điểm va chạm | Xử lý |
| :-- | :-- |
| Tên project compose `cvat`, 18 `container_name` cố định | `name: atinlabel`, bỏ `container_name` |
| Cổng 8080, 8090 (Traefik), 8081 (hub cũ) | Chỉ mở **8088**; AI engine không mở cổng ra ngoài |
| Volume `/mnt/atin/docker-data/cvat/...` | Thư mục mới qua `ATINLABEL_DATA_DIR`; script từ chối chạy nếu trỏ vào thư mục của CVAT |
| Tag image `cvat/server:dev`, `cvat/ui:dev` | `atinlabel/server`, `atinlabel/ui`, `atinlabel/ai-engine` |
| Traefik đọc Docker socket nên thấy cả container CVAT | Ràng buộc theo nhãn riêng và đổi tên mọi router, service |
| Cookie `sessionid`, `csrftoken`, `sessionfresh` | Trình duyệt **không** tách cookie theo cổng: đổi cả ba tên, sửa `axios-config.ts`, `iam/middleware.py`, `iam/schema.py`, SDK |
| Tên host `cvat-server`, `opa` | Giữ trong mạng Docker riêng, không nối vào `cvat_cvat` |

**Nghiệm thu:** chạy cùng lúc bản gốc và app mới; đăng nhập cả hai trên một trình duyệt, F5 cả hai, không bên nào bị văng. Dừng app này không ảnh hưởng app kia.

## 2.3 Gỡ backend không dùng
Database mới bắt đầu trống nên **không cần xử lý khoá ngoại cũ**. Gỡ từng app, mỗi app một task: **webhooks → consensus → quality_control → log_viewer → growth**.

| Nơi cần sửa | Việc |
| :-- | :-- |
| `settings/base.py`, `urls.py` | `INSTALLED_APPS`, queue, enum schema, ClickHouse |
| `engine/serializers.py:70`, `:3865` | Tham chiếu `Webhook` |
| `events/{handlers,signals,utils}.py` | Tham chiếu `Webhook`, `WebhookDeliveryError` |
| `redis_handler/cron.py`, `backend_entrypoint*`, `Dockerfile`, `requirements/` | Queue, ClickHouse, `components/analytics` |

- `growth`: kiểm tra phụ thuộc trước; nếu gắn với đăng ký tài khoản thì chỉ ẩn.
- **Giữ `events`** (engine và bộ xử lý lỗi đang dùng), bỏ phần ClickHouse.
- **Giữ** `SourceType.CONSENSUS`, tương thích `consensus_replicas`, Ground Truth, replica: cần để **import backup từ CVAT**.
- Không sửa migration cũ của `engine`.

**Nghiệm thu:** `manage.py check`, `migrate` trên DB trống, `makemigrations --check` đều sạch; test các app còn lại không tệ hơn baseline.

## 2.4 Gỡ frontend không dùng
Xoá các trang quality, consensus, webhooks, analytics, lời nhắc GitHub star, cùng action, reducer, route và lớp tương ứng trong `cvat-core`.
- `review-reducer.ts`, `issues-aggregator.tsx`, `canvas-wrapper.tsx`: chỉ bỏ quality conflict, **giữ issue của reviewer**.
- `ChunkQuality`, `image_quality` là chất lượng ảnh, không xoá nhầm.

**Nghiệm thu:** `yarn type-check`, build đạt; duyệt hết menu không link chết.

## 2.5 Compose và repo
Viết lại compose còn 11 service (README mục 5). Gộp worker `import export notifications cleaning`. Xoá `components/analytics`, `components/serverless`, `serverless/`, `helm-chart/`, `nuctl-*`, workflow phát hành của CVAT gốc. Chỉ xoá Nuclio sau khi 3.4 đạt.
