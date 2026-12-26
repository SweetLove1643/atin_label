# 05. Phase 4: Giao diện và thống kê

**Mục tiêu:** mở project, task hay job là thấy ngay tiến độ và tình trạng dữ liệu.
**Nguyên tắc:** giữ Ant Design và React hiện có, không đổi framework.

## 5.1 Khung giao diện
- Thanh bên trái thu gọn được: Projects, Tasks, Jobs, Models, Requests, Storage. Cài đặt và tài khoản ở dưới.
- Bộ màu, khoảng cách, bo góc khai báo một chỗ bằng theme của Ant Design; có sáng và tối. Màu đang viết cứng trong SCSS phải đổi dần sang biến, nếu không chế độ tối sẽ lỗi.
- Breadcrumb Project › Task › Job ở mọi trang.
- Trang chủ "Việc của tôi": job được giao, job gần đây, lượt autolabel đang chạy.

## 5.2 Trang Project

```text
Projects › Kho hàng                                   [Autolabel] [Export] [⋮]
┌ Ảnh ─────────┬ Đã có nhãn ────┬ Object ───────┬ Job xong ──────┐
│ 12.400       │ 9.110 (73%)    │ 48.302        │ 31 / 50        │
└──────────────┴────────────────┴───────────────┴────────────────┘
[ Tasks ] [ Statistics ] [ Labels ] [ Members ]
 Statistics: số object theo nhãn · nguồn nhãn (tay / auto / auto đã sửa)
             phân bố độ tin cậy · tiến độ theo người
```

*(Số trong hình là ví dụ.)* Trang Task có cùng bố cục, thêm bảng job. Thẻ trong danh sách Project và Task có thanh tiến độ nhỏ.

## 5.3 API thống kê
`GET /api/{projects,tasks,jobs}/{id}/statistics`

| Nhóm | Chỉ số |
| :-- | :-- |
| Dữ liệu | Tổng ảnh, có nhãn, trống, đã xoá; độ phân giải |
| Object | Theo nhãn, theo loại hình, trung bình mỗi ảnh |
| Nguồn | `manual`, `auto`, `semi-auto`, `file` |
| Chất lượng AI | Phân bố `score` của nhãn auto; tỷ lệ nhãn auto đã bị sửa |
| Tiến độ | Job theo stage, state, người được giao; issue còn mở |
| Kích thước | Nhỏ / vừa / lớn theo diện tích box |

Quy ước, ghi rõ trên giao diện:
- Track đếm là **một** object; số keyframe hiện riêng.
- Ảnh có nhãn khi có ít nhất một tag, shape, hoặc track đang hiện ở ảnh đó.
- Mặc định bỏ job Ground Truth và replica để không đếm đôi.
- "Tỷ lệ bị sửa" không tính nhãn auto đã bị xoá, vì dữ liệu đó không còn.

Kỹ thuật:
- Tính bằng truy vấn gộp ở database, không tải annotation về Python. Riêng track cần xử lý khoảng hiển thị: tính theo lô.
- Cache theo `updated_date`; dữ liệu lớn thì tính ở worker và hiện "tính lúc ...".
- Quyền xem giống quyền xem project, task, job tương ứng.
- Danh sách project/task không gọi API thống kê cho từng dòng; dùng số gộp một lần.

**Nghiệm thu:** test đối chiếu với bộ dữ liệu nhỏ đếm tay, có đủ track, tag, ảnh xoá, job replica. Task T4 trả lời ≤ 2 giây khi chưa cache. User không có quyền nhận 403.

## 5.4 Thống kê job trong editor
Thay hộp Statistics cũ bằng ngăn kéo dùng cùng biểu đồ. Có thay đổi chưa lưu thì tính tại trình duyệt như hiện nay (`cvat-core/src/statistics.ts`). Bấm vào một nhãn thì lọc các ảnh có nhãn đó.

## 5.5 Biểu đồ
Dùng `chart.js` có sẵn, chỉ tải khi mở tab. Có bảng số đi kèm và nút tải CSV. Màu nhãn khớp màu nhãn của project.

## Cổng ra
- [ ] Chụp màn hình mọi trang, sáng và tối, ở 1366×768 và 1920×1080
- [ ] Các luồng cũ (tạo, sửa, export, phân quyền) vẫn chạy
- [ ] **Mốc M2:** chủ sản phẩm duyệt giao diện trước khi làm editor
