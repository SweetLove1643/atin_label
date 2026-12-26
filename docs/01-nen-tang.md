# 01. Phase 0: Nền tảng

## 0.1 Git
1. `.gitignore`: thêm `nuctl-*`, `dist/`, `*.log`, `.env`, `dev/agy/state/`, và dữ liệu riêng từng máy: `model-hub/{models,logs,outputs}/`, `model-hub/registry/models.json` (tạo `models.example.json`).
2. Chạy `git add -n .` và rà soát: không có secret, weight, file trên 20 MB.
3. `git init`, commit và tag `baseline`. Làm việc trên nhánh `develop`.

**Nghiệm thu:** `git ls-files | grep -E 'nuctl|\.env$|\.pt$|registry/models.json'` không ra gì.

## 0.2 Bộ chạy `agy`
Theo [09-dieu-phoi-agy.md](09-dieu-phoi-agy.md). Chạy thử bằng **một task nhỏ, dễ kiểm** (0.5) trước khi giao việc lớn.

## 0.3 Môi trường dev
- Compose dev chỉ dùng volume cục bộ, **không** có đường dẫn `/mnt/atin`. Nền ban đầu: `docker-compose.yml.pre-migration`.
- AI engine chạy CPU với model nhỏ, đủ kiểm tra tính đúng, không dùng để kết luận tốc độ.
- Giới hạn RAM cho WSL và Docker để máy không treo.

**Nghiệm thu:** đăng nhập, tạo task, vẽ, lưu được.

## 0.4 Dữ liệu chuẩn và số đo gốc
`dev/bench/` tạo bốn task và script đo:

| Task | Nội dung | Dùng để đo |
| :-- | :-- | :-- |
| T1 | 200 ảnh JPEG 1080p | Autolabel ảnh |
| T2 | Video 1080p, 200 frame | Autolabel video |
| T3 | 50 ảnh, 300 box mỗi ảnh | Canvas |
| T4 | 1.000 ảnh, 4 job | Chuyển frame, chạy song song |

Đo riêng từng bước autolabel (đọc frame, mã hoá, model, chuyển đổi, lưu DB) và editor (chuyển frame p50/p95, FPS khi zoom, dung lượng JS). Ghi vào `docs/reports/baseline.md`.

Nếu số đo bác bỏ giả thuyết A1/A2 trong `00-review.md` thì sửa plan Phase 2 trước khi làm.

## 0.5 Sửa nhỏ ở model-hub (task chạy thử cho `agy`)
- Preload model không tồn tại chỉ cảnh báo một dòng; sửa tên trong `.env.example`.
- Không ghi log cho `GET /health` thành công.
- Sửa 2 test đang lỗi bằng registry giả trong `tmp_path`.

**Nghiệm thu:** `python -m pytest -q` trong `model-hub` không còn lỗi (hiện: 64 đạt, 2 lỗi, 1 bỏ qua).
