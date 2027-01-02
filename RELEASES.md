# Lịch sử phát hành

## v1.3.0 (2027-01-02)

**Mới**
- Re-autolabel từ ảnh đang mở tới ảnh N, đủ 3 chế độ; có tiến độ, nút dừng và hoàn tác cả lượt.
- Nhớ mức zoom và vị trí giữa các ảnh, cả khi mở lại job. Nút Fit đưa về vừa khung.
- Workspace audio có thanh trạng thái.
- Tag lưu điểm tin cậy của model như box.
- Cửa sổ About có link tới mã nguồn.

**Sửa**
- Undo một gợi ý đã nhận thì gợi ý hiện lại.
- Mask và skeleton được chọn theo đúng hình, không theo khung chữ nhật bao quanh.
- Phím `y` giữ box kém tin cậy: lựa chọn được lưu, mở lại job vẫn còn. Nguồn của nhãn đổi từ auto sang semi-auto.
- Import file zip hỏng, hoặc nhãn có label mà task không có, báo lỗi sau khoảng 1 giây (trước đây khoảng 60 giây).
- Tự đổi mật khẩu thì các phiên đăng nhập khác bị đăng xuất. Access token cá nhân vẫn dùng được.

**Khác**
- Bỏ các test Cypress và cấu hình CI của CVAT, không còn dùng.
- Lần tải trang đầu còn 4,5 MB JavaScript (bản gốc 10,1 MB).
- Có migration `0112_labeledimage_score`, chỉ thêm một cột. Quay về v1.2.0 sẽ khôi phục database từ bản backup trước khi cập nhật.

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
