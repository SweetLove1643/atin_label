# Số đo gốc (code CVAT 2.83.1-alpha, trước khi tối ưu)

Đo 2026-12-27 trên máy dev (Windows 11, Docker 8 GB RAM, không GPU). Dữ liệu tổng hợp 1080p từ `dev/bench/`. Dùng để so trước/sau trên **cùng máy**, không suy ra tốc độ của server.

## Đọc và mã hoá frame, ms mỗi frame (40 frame, trung vị / p95)

| Bước | T1: ảnh | T2: video |
| :-- | --: | --: |
| **Autolabel hiện tại** (`_get_image`) | **161 / 229** | **313 / 526** |
| Dùng lại một frame provider | 0,4 / 8,9 | 94,9 / 102,6 (gồm mã hoá PNG) |
| Chỉ giải mã ra mảng ảnh | 29,0 / 42,6 | 10,2 / 16,4 |
| Mã hoá PNG | 99,7 / 116,4 | 86,1 / 92,2 |
| Mã hoá JPEG q95 | 10,0 / 11,6 | 8,8 / 9,8 |

**Kết luận:** giả thuyết A1 và A2 trong `00-review.md` đúng. Đọc lại chunk ở mỗi frame và mã hoá PNG chiếm phần lớn thời gian; model không phải nút thắt.

## Tải chunk ảnh qua HTTP (T4, chunk 36 ảnh, khoảng 9,5 MB, 21 lần đo)

| | p50 | p95 | Dung lượng |
| :-- | --: | --: | --: |
| Trình duyệt chấp nhận gzip (mặc định) | 525 ms | 567 ms | 9,47 MB |
| Không nén | 221 ms | 250 ms | 9,58 MB |

**Kết luận:** D1 đúng. Nén gzip tốn thêm khoảng 300 ms mỗi chunk để giảm khoảng 1% dung lượng.

Chưa đo: tốc độ suy luận trên GPU, FPS của canvas, dung lượng JS.
