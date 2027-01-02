# ATIN Label

Ứng dụng gán nhãn ảnh và video của team ATIN, tách từ mã nguồn CVAT 2.83.1 và chạy độc lập với CVAT đang dùng. README gốc: [README.cvat.md](README.cvat.md). Lịch sử phát hành: [RELEASES.md](RELEASES.md).

## Tính năng chính

| Nhóm | Có gì |
| :-- | :-- |
| Model gợi ý khi mở ảnh | Gắn mã 5 số của model vào project/task; mở ảnh là có gợi ý. Apply all (`Shift+A`), Reject all (`Shift+R`), hoặc bấm nhận từng object |
| Autolabel | Chạy cho task, job hoặc nhiều task cùng lúc; chạy lại riêng ảnh lỗi; hoàn tác cả lượt |
| Re-autolabel | Một ảnh có xem trước và kéo ngưỡng để lọc, hoặc từ ảnh đang mở tới ảnh N. 3 chế độ: thay nhãn auto, chỉ thêm phần thiếu, thay tất cả |
| SAM 2 | Bấm vào vật thể để ra mask |
| Tìm bằng chữ | Nhập mô tả bằng tiếng Anh, ví dụ `bus`, để tìm vật thể |
| Quản lý model | Thêm, thử, bật/tắt, thay weight, quay lại bản cũ, xoá ngay trên web |
| Quản lý tài khoản | Trang Users cho admin: tạo, sửa, khoá, xoá, đặt mật khẩu mới |
| Thống kê | Project, task, job; xuất CSV |
| Editor | Tự lưu mỗi 2 phút, trạng thái lưu, nhớ mức zoom, duyệt box kém tin cậy (`w` tới, `y` giữ, `u` xoá) |
| Chuyển dữ liệu | Import file Backup từ CVAT |

## Chạy và vận hành

- Cài đặt, cập nhật, backup, quay lại bản cũ: [docs/van-hanh.md](docs/van-hanh.md).
- Tải model SAM 2 và tìm bằng chữ (một lần): `docker exec atinlabel-ai_engine-1 python -m scripts.download_weights sam2-small text-small`.
- Kế hoạch và tình trạng: [docs/README.md](docs/README.md), [docs/11-ke-hoach-v1.2.md](docs/11-ke-hoach-v1.2.md).

## Mã nguồn

| Thư mục | Nội dung |
| :-- | :-- |
| `cvat/` | Server Django |
| `cvat-ui/`, `cvat-core/`, `cvat-canvas/` | Giao diện web |
| `model-hub/` | AI engine (FastAPI, GPU) |
| `tools/` | Công cụ chuyển dữ liệu từ CVAT |
| `dev/` | Môi trường và script kiểm tra |

## Giấy phép

ATIN Label phát hành theo [AGPL-3.0](LICENSE). App là bản sửa đổi của CVAT; phần mã của CVAT giữ giấy phép MIT, xem [licenses/CVAT-MIT.txt](licenses/CVAT-MIT.txt). Các thành phần AI và giấy phép của chúng: [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).
