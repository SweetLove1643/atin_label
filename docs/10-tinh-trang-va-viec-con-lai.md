# 10. Tình trạng và việc còn lại

**Cập nhật: 2027-01-02, bản v1.3.0.** Cả 8 phase đã code xong và đã đưa lên server http://<server-ip>:8088. Lịch sử phát hành: [RELEASES.md](../RELEASES.md).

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
| K11 Hai app cùng dùng GPU | Đạt với tải autolabel 4 phút, 3.300 ảnh: trang CVAT cũ trung vị 70 ms (lúc nghỉ 77 ms), chậm nhất 0,7 giây. VRAM giữ 3,3 GB. Chưa chạy autolabel trên CVAT cũ cùng lúc |
| K12 Dùng 30 phút | Đạt: vẽ, zoom, lưu và chuyển ảnh liên tục 30 phút, bộ nhớ đi ngang 27–32 MB, không lỗi |

## Số đo

| Việc | Kết quả |
| :-- | :-- |
| Chuyển ảnh trong editor | Trung vị 58 ms, 95% dưới 95 ms (chỉ tiêu 100 ms) |
| JavaScript tải lần đầu | 10,1 MB xuống 4,5 MB, giảm 55% (chỉ tiêu 40%) |
| Re-autolabel nhiều ảnh | 5 ảnh 14 giây kể cả nạp model; cả job khoảng 20 ảnh mỗi giây |
| FPS khi zoom | 100 box 42, 500 box 30, 1.000 box 25, 2.000 box 17 (chỉ tiêu: 300 box từ 30 FPS) |
| Quay lui bản trước | 44 giây, dữ liệu giữ nguyên |
| SAM 2 trên GPU | Lần bấm đầu 13 giây (nạp model), sau đó 0,15–0,3 giây |
| Tìm bằng chữ | 0,2–2,2 giây mỗi ảnh |

## Còn lại
- K10: đăng nhập thật cả hai app trong một trình duyệt. Cần tài khoản CVAT cũ, bạn thử khoảng 2 phút.
- Issue cũ xem, trả lời, đóng được; không tạo mới được vì đã bỏ chế độ Review.

## Quy ước làm việc
- Mỗi bản vá là một commit riêng; mỗi mốc có tag; cập nhật lớn thì sửa README, RELEASES và ra bản mới.
- Server có người dùng thật: chỉ thử trên dữ liệu QC, cập nhật khi không có ai đang làm.
- Script kiểm tra: [dev/qc/README.md](../dev/qc/README.md).
