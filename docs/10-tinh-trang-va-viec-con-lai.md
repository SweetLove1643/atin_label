# 10. Tình trạng và việc còn lại

**Cập nhật: 2026-12-29, bản v1.1.0.** Cả 8 phase đã code xong và đã đưa lên server http://192.168.1.183:8088. Lịch sử phát hành: [RELEASES.md](../RELEASES.md).

## Nghiệm thu cuối (mục 8.3)

| # | Kết quả |
| :-- | :-- |
| K1 Vẽ, lưu, F5 | Đạt |
| K2 Export/import | Đạt với COCO, YOLO, CVAT XML |
| K3 Engine tắt | Đạt, không mất nhãn |
| K4 Engine tắt giữa chừng | Đạt; có nút hoàn tác |
| K5 Re-autolabel | Đạt: nhãn vẽ tay được giữ, Undo một bước. Chế độ "chỉ thêm phần thiếu" đúng ở phần xem trước; phần thêm mới có test tự động |
| K6 Vòng đời model | Đạt |
| K7 Thống kê | Đạt, khớp với đếm trực tiếp nhãn; CSV đọc đúng tiếng Việt |
| K8 Ba người cùng lúc | Đạt với 3 tài khoản khác nhau |
| K9 User thường | Đạt |
| K10 Hai app cùng trình duyệt | Tên cookie đã tách. **Chưa** đăng nhập thật cả hai (không có tài khoản CVAT cũ) |
| K11 Hai app cùng dùng GPU | **Chưa** thử tải nặng cùng lúc, vì CVAT cũ đang phục vụ. App mới giới hạn 40% VRAM |
| K12 Dùng 30 phút | Mới thử bản ngắn: 75 giây, hơn 1.000 lần chuyển ảnh, bộ nhớ không tăng |

## Số đo

| Việc | Kết quả |
| :-- | :-- |
| Chuyển ảnh trong editor | Trung vị 58 ms, 95% dưới 95 ms (chỉ tiêu 100 ms) |
| JavaScript tải lần đầu | 10,1 MB xuống 6,4 MB, giảm 37% (chỉ tiêu 40%, chưa đạt) |
| SAM 2 trên GPU | Lần bấm đầu 13 giây (nạp model), sau đó 0,15–0,3 giây |
| Tìm bằng chữ | 0,2–2,2 giây mỗi ảnh |

FPS khi zoom ảnh có rất nhiều box chưa đo lại.

## Còn thiếu so với kế hoạch
- Chạy re-autolabel "từ ảnh này tới ảnh N" với 3 chế độ. Thay thế: chạy cho cả job, có tuỳ chọn chỉ ảnh chưa có nhãn.
- Nhớ mức zoom; workspace audio chưa có thanh trạng thái.
- Phím "giữ" box kém tin cậy (`y`) chỉ nhớ tới khi mở lại job.
- 3 bài test Cypress cũ của CVAT dùng tên class đã đổi, cần sửa nếu muốn dùng lại.
- `deploy.sh --rollback` chưa chạy thật trên server.
- Tag không lưu điểm tin cậy; file zip hỏng ở trang Import mất khoảng 60 giây mới báo lỗi.

## Cần bạn quyết
1. Có khoá tự đăng ký tài khoản không? Hiện ai mở được địa chỉ app cũng tạo được tài khoản user thường.
2. Có bật backup hằng ngày không? Mẫu có trong [van-hanh.md](van-hanh.md).
3. Khi nào thử K11 (hai app cùng dùng GPU)?

## Quy ước làm việc
- Mỗi bản vá là một commit riêng; mỗi mốc có tag; cập nhật lớn thì sửa README, RELEASES và ra bản mới.
- Server có người dùng thật: chỉ thử trên dữ liệu QC, cập nhật khi không có ai đang làm.
- Script kiểm tra: [dev/qc/README.md](../dev/qc/README.md).
