# 11. Kế hoạch v1.2: sửa theo review của chủ dự án

Nguồn: [review_by_onwer.md](review_by_onwer.md), 2026-12-29. **Trạng thái từng việc nằm ở bảng cuối trang.**

## Đánh giá
**Giữ nguyên:** cách quản lý model (ready/loaded, bật/tắt), tốc độ, giao diện sáng/tối. Mọi thay đổi dưới đây không được làm kém ba điểm này.

**Nguyên nhân chung của các nhược điểm:** v1.1 còn giữ gần hết giao diện của CVAT. v1.2 bỏ phần thừa và lấy "model gợi ý, người duyệt" làm luồng chính.

**Đã trả lời:** không khoá tự đăng ký, không backup hằng ngày, không cần thử chạy song song với CVAT cũ, app sẽ lên GitHub công khai.

## Nội dung

### R1. Tạo project/task
- **R1-1** Bỏ hẳn mục Advanced configuration và Quality. Các giá trị dùng đúng mặc định hiện tại.
- **R1-2** Làm lại phần tạo label: mỗi label một dòng (màu, tên, loại hình), gõ tên rồi Enter là thêm, dán nhiều tên một lần; thuộc tính mở ra khi cần; lấy label từ model và dán JSON nằm trong nút phụ.

### R2. Màn hình label
- **R2-1** Thanh công cụ chỉ còn: con trỏ, chọn, di chuyển, xoay, vừa khung, phóng vùng, AI, chữ nhật, polygon, polyline. Nhãn loại khác đã có vẫn hiển thị, export được.
- **R2-2** Bỏ các chế độ Attribute, Single shape, Tag, Review; chỉ còn một chế độ. Ảnh 3D và audio vẫn tự mở đúng màn hình của nó.
- **R2-3** Settings chỉ còn các mục cơ bản. Mục bị bỏ trở về mặc định, kể cả khi trình duyệt đã lưu giá trị cũ.
- **R2-4** Bỏ bộ lọc nâng cao trong màn hình label.

### R3. Khung app
- **R3-1** Bỏ Organization khỏi giao diện và đóng API của nó. Bảng dữ liệu giữ lại (trên server đang trống), vì phân quyền còn tham chiếu.
- **R3-2** Bỏ link và tên CVAT trong giao diện. Giữ tên định dạng file (`CVAT for images 1.1`) và dòng bản quyền mà giấy phép MIT bắt buộc.
- **R3-3** Bỏ bộ lọc nâng cao ở các trang danh sách; giữ ô tìm kiếm và sắp xếp.
- **R3-4** Trang **Users** trong menu, chỉ admin thấy.

### R4. API và mã model
- **R4-1** Admin tạo, sửa, khoá, xoá user, đặt lại mật khẩu. Không tự xoá mình, không xoá hay hạ quyền admin cuối cùng.
- **R4-2** Mỗi model có mã 5 chữ số, không trùng, không đổi khi thay weights; model cũ được cấp mã tự động.
- **R4-3** Project và task có trường `model_code`. Task để trống thì dùng của project.
- **R4-4** Ô nhập mã ngay dưới "Assigned to"; mã hiện ở trang Models và bấm để chép.

### R5. Model gợi ý khi mở ảnh
- Mở ảnh thì model đã gắn chạy trên cả ảnh; kết quả hiện nét đứt, **chưa phải nhãn và không được lưu**.
- Cạnh Undo/Redo có **Apply all** và **Reject all**. Bấm vào từng gợi ý để nhận riêng nó.
- Chuyển ảnh thì gợi ý chưa nhận bị bỏ. Nhận nhầm thì Undo một bước.
- Gợi ý trùng với nhãn đã có không hiện, nên mở lại ảnh đã làm không bị nhãn chồng.
- Lật ảnh nhanh không gửi yêu cầu thừa. Engine tắt thì vẫn label tay bình thường.

### R6. Giấy phép và phát hành
- `LICENSE` thành AGPL-3.0; giữ nguyên bản MIT của CVAT/Intel trong `licenses/`; liệt kê giấy phép YOLO, YOLO-World, SAM 2, CLIP.
- Soát bí mật trong toàn bộ lịch sử git trước khi đưa lên GitHub.

## Hai điểm làm khác yêu cầu
1. **Xem mật khẩu:** không làm. Mật khẩu được lưu dạng băm, không đọc ngược được; muốn xem thì phải lưu bản đọc được của mọi người, trong một app ai cũng đăng ký được. Thay vào đó admin đặt mật khẩu mới hoặc bấm tạo ngẫu nhiên, và thấy mật khẩu đó một lần để gửi cho người dùng.
2. **Thay Django:** không thay. Django cùng 3 worker dùng khoảng 1,5 GB RAM trên server; AI engine riêng nó đã 2 GB. Thời gian chuyển ảnh trung vị 58 ms. Viết lại phải làm lại phân quyền, import/export, hàng đợi và chuyển dữ liệu, mà người dùng gần như không thấy nhanh hơn.

## Hệ quả cần biết
- Bỏ Advanced nghĩa là không còn chia task thành nhiều job khi tạo (Segment size): mỗi task mới là một job.
- Bỏ Merge/Split nghĩa là không còn nối track khi label video.

## Trạng thái
| Việc | Trạng thái |
| :-- | :-- |
| R1-1 | Đã merge, đã thử trên trình duyệt |
| R1-2 | Đã merge, đã thử trên trình duyệt |
| R2-1 | Đã merge, đã thử trên trình duyệt |
| R2-2 | Đã merge, đã thử trên trình duyệt |
| R2-3 | Đã merge, đã thử trên trình duyệt |
| R2-4 | Đã merge, đã thử trên trình duyệt |
| R3-1 | Đã merge, đã mở thử mọi trang |
| R3-2 | Đã merge, đã mở thử mọi trang |
| R3-3 | Đã merge, đã mở thử mọi trang |
| R3-4 | Đã merge, đã mở thử mọi trang |
| R4-1 | Đã merge, chưa thử trên trình duyệt |
| R4-2 | Đã merge, chưa thử trên trình duyệt |
| R4-3 | Đã merge, chưa thử trên trình duyệt |
| R4-4 | Đã merge, chưa thử trên trình duyệt |
| R5 | Đang làm |
| R6 | Xong |
