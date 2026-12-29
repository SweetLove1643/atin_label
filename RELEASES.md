# Lịch sử phát hành

## v1.2.0 (2026-12-30)

Theo review của chủ dự án: [docs/review_by_onwer.md](docs/review_by_onwer.md).

**Mới**
- Mỗi model có mã 5 chữ số. Gắn mã vào project hoặc task (ô dưới "Assigned to") thì mở ảnh là model tự gợi ý nhãn trên cả ảnh.
- Nhận gợi ý bằng Apply all (`Shift+A`), Reject all (`Shift+R`), hoặc bấm từng object. Gợi ý chưa nhận không được lưu.
- Trang Users cho admin: tạo, sửa, khoá, xoá tài khoản, đặt mật khẩu mới.
- Phần tạo label mới: một bảng, gõ tên rồi Enter, dán nhiều tên một lần.

**Đã bỏ**
- Advanced configuration và Quality khi tạo task; Organization; bộ lọc nâng cao.
- Các chế độ Attribute, Single shape, Tag, Review; các công cụ points, ellipse, cuboid, mask, skeleton, tag, OpenCV, merge, split, group, join, slice. Nhãn cũ thuộc các loại này vẫn hiển thị và export được.
- Tên và link CVAT trong giao diện.

**Khác**
- Giấy phép: AGPL-3.0, phần mã của CVAT giữ MIT.
- Có migration `0111_model_code`, chỉ thêm cột, không đổi dữ liệu cũ.

## v1.1.0 (2026-12-29)

- Re-autolabel từng ảnh, có xem trước và 3 chế độ.
- Autolabel nhiều task, chạy lại riêng ảnh lỗi, nút hoàn tác lượt autolabel.
- SAM 2 và tìm vật thể bằng chữ.
- Thống kê project, task, job.
- Thanh trạng thái, tự lưu mỗi 2 phút, duyệt box kém tin cậy.
- Lần tải trang đầu nhẹ hơn 37% (JavaScript 10,1 MB xuống 6,4 MB).
- Sửa lỗi: thay đổi làm trong lúc đang lưu từng bị coi là đã lưu.

## v1.0.0 (2026-12-27)

- App độc lập ở cổng 8088, gỡ Quality control, Consensus, Webhooks, Analytics.
- Autolabel nhanh trên GPU, không mất nhãn khi engine lỗi.
- Quản lý model trên web, preset theo dự án.
- Import dữ liệu từ CVAT.
