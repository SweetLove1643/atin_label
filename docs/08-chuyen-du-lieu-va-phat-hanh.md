# 08. Phase 6: Chuyển dữ liệu, QC, phát hành

## 8.1 Chuyển dữ liệu từ CVAT
Dùng **Backup Project / Backup Task** của CVAT (file `.zip`), không dùng Export dataset, vì backup giữ cả ảnh, cách chia job và nhãn.

| Giữ được | **Không** giữ, phải làm lại |
| :-- | :-- |
| Ảnh/video, nhãn và thuộc tính | Tài khoản, organization, phân quyền |
| Tag, shape, track, group, nguồn nhãn, score | Người tạo, người được giao |
| Cách chia job, ảnh đã xoá, hướng dẫn gán nhãn | Issue và bình luận review |
| Status của task, job | Stage/state chi tiết: cần kiểm thử, xem như không giữ |

Bảng này dựa trên `engine/backup.py`; phải kiểm chứng bằng backup thật.

- Trang **Import from CVAT**: thả nhiều file zip, xếp hàng, xem tiến độ từng file, thử lại file lỗi.
- Công cụ `tools/migrate_from_cvat.py` cho dữ liệu lớn: đọc CVAT cũ qua API (**chỉ đọc**), import sang app mới, chạy tiếp được khi đứt quãng, không import trùng.
- **Đối chiếu tự động** sau khi import: số ảnh, job, tag, shape, track theo từng nhãn ở hai bên. Lệch thì báo đỏ.
- Đường đi ngược: backup từ app mới import lại được vào CVAT, để team không bị khoá vào app này. Kiểm thử với đúng phiên bản CVAT trên server.

**Nghiệm thu:** chuyển ít nhất một project ảnh, một task video có track, một task có mask; đối chiếu khớp 100%.

## 8.2 Cài lên server
App cần image Docker riêng, nên có bước build, nhưng gói trong một lệnh:

```bash
git clone <repo> ~/atin-label && cd ~/atin-label
./deploy.sh            # lần đầu và mỗi lần cập nhật
```

`deploy.sh` làm lần lượt: kiểm tra Docker, GPU, đĩa trống, cổng 8088 → tạo `.env` kèm secret ngẫu nhiên nếu chưa có → build → backup DB của app này nếu đã có dữ liệu → khởi động → chờ khoẻ → hướng dẫn tạo admin.

- Không có lệnh nào đụng container, volume, mạng của CVAT. Không có `down -v`, `docker system prune`.
- `./deploy.sh --rollback` về image trước; phiên bản nào đổi database thì khôi phục cả bản backup đi kèm.
- `./backup.sh` cho DB và danh sách model; kèm mẫu cron.
- File `.sh` phải là LF và có quyền thực thi trong git.

**Nghiệm thu:** cài trên máy sạch không cần sửa tay. CVAT cũ vẫn chạy bình thường trước, trong và sau khi cài.

## 8.3 Kiểm thử cuối

| # | Kịch bản | Kỳ vọng |
| :-- | :-- | :-- |
| K1 | Tạo project, task ảnh và video, vẽ, lưu, F5 | Nhãn còn nguyên |
| K2 | Export YOLO và COCO, import lại | Số object khớp |
| K3 | Autolabel có Clean khi AI engine đang tắt | **Không mất nhãn** |
| K4 | Tắt engine giữa lượt chạy | Báo rõ, phần đã lưu còn, hoàn tác được |
| K5 | Re-autolabel đủ ba chế độ | Nhãn tay và nhãn đã sửa được giữ đúng quy tắc |
| K6 | Thêm → test → dùng → xoá model trên web | Không cần terminal |
| K7 | Thống kê project, task, job | Khớp số đếm tay |
| K8 | 3 người làm cùng lúc | Không lẫn nhãn, không treo |
| K9 | User thường gọi API quản lý model | 403 |
| K10 | Đăng nhập CVAT và app mới cùng trình duyệt | Không văng nhau |
| K11 | Hai app cùng autolabel trên một GPU | Không hết VRAM, hoặc báo lỗi rõ và tự hồi phục |
| K12 | Dùng liên tục 30 phút | Không treo, bộ nhớ không tăng mãi |

## 8.4 Đưa team vào dùng
1. Một, hai người dùng thử với một project **bản sao**. CVAT vẫn là bản chính.
2. Sửa lỗi, rồi chuyển từng project. Mỗi project chỉ có **một** nơi được sửa tại một thời điểm; ghi "đã chuyển" vào tên project cũ.
3. Giữ CVAT cũ cho tới khi mọi project đã đối chiếu.
