# 10. Tình trạng và việc còn lại

**Cập nhật: 2026-12-27, 23:35.** Tạm dừng theo yêu cầu. Muốn làm tiếp: mở lại phiên và nhắn "tiếp tục"; Claude đọc file này trước.

## Đang chạy ở đâu

| Nơi | Tình trạng |
| :-- | :-- |
| Server, http://192.168.1.183:8088 | **Đang chạy**, 11 dịch vụ. Bản `rel-20261227-155327-11fb1c1` (code `11fb1c1`). Dữ liệu ở `/mnt/atin/atinlabel/data`, tự backup trước mỗi lần cập nhật |
| CVAT cũ và dịch vụ khác trên server | Không thay đổi, đã đối chiếu sau mỗi lần cập nhật |
| Máy dev | Không còn agy, lịch hẹn hay container nào của dự án đang chạy. Dữ liệu dev còn trong volume `atinlabel_dev_*` |
| Code | Nhánh `develop`. Chỉ có ở máy dev và server, chưa đẩy lên GitHub |

## Các phase

| Phase | Tình trạng |
| :-- | :-- |
| 0 Nền tảng, 1 Tách app | Xong |
| 2 Autolabel | Xong. Trên GPU: 40 ảnh 3,3 s, 400 ảnh 30,3 s; box khớp chạy trực tiếp model |
| 3 Quản lý model | Xong, gồm preset theo dự án |
| 4 Giao diện, thống kê | 2/3. Còn P4-3 |
| 5 Editor | 2/5. Còn P5-2, P5-4, P5-5 |
| 6 Chuyển dữ liệu, phát hành | Chức năng xong. Còn nghiệm thu cuối |
| 7 AI nâng cao | 0/3. P7-2 đang dở; còn P7-1, P7-3 |

## Task chưa xong

| Task | Nội dung | Đang ở đâu | Bước tiếp |
| :-- | :-- | :-- | :-- |
| **P5-4** | Re-autolabel từng ảnh, xem trước, 3 chế độ; nút hoàn tác lượt autolabel | Worktree `P5-4-reauto`: agy mới đọc code, **chưa có dòng code nào** | Chạy với `--fresh` vì đề bài đã bổ sung |
| **P4-3** | Thống kê project, task, job | Worktree `P4-3-stats-ui`: **chưa có code**. Đã quyết: biểu đồ SVG tự viết, không có tab Members | Chạy với `--feedback dev/agy/state/feedback.md` |
| **P7-2** | SAM 2: bấm ra mask | Nhánh `agy/P7-2-sam2`, commit `0947901`: khoảng 2.000 dòng, **chưa xong, chưa review, chưa chạy test** | Merge `develop` vào nhánh, agy làm tiếp phiên cũ, rồi review |
| P5-2 | Tăng tốc canvas, tách gói JavaScript | Chưa bắt đầu | Chạy độc lập được |
| P5-5 | Bố cục editor, phím tắt, tự lưu | Chưa bắt đầu | Sau P5-4 và P4-3 |
| P7-1 | Autolabel nhiều task, chạy lại frame lỗi | Chưa bắt đầu | Sau P5-4 |
| P7-3 | Tìm vật thể bằng chữ | Chưa bắt đầu | Sau P5-4 và P7-2 |

Đề bài: `dev/agy/tasks/`. Đang dở nằm trong `dev/agy/worktrees/`.

Thứ tự đề xuất: P5-4 + P4-3 + P7-2 → P5-2 + P7-1 → P5-5 + P7-3 → nghiệm thu, báo cáo phase, dọn dữ liệu QC.

## Nghiệm thu cuối (mục 8.3)

| # | Kết quả |
| :-- | :-- |
| K1 Vẽ, lưu, F5 | **Chưa** thử trọn vẹn bằng tay trên trình duyệt |
| K2 Export/import | Đạt với COCO, YOLO và CVAT XML. Mỗi định dạng chỉ giữ loại đối tượng nó hỗ trợ |
| K3 Engine tắt | Đạt, không mất nhãn |
| K4 Engine tắt giữa chừng | Báo lỗi và giữ phần đã lưu: đạt. Hoàn tác đã thử riêng qua API: đạt |
| K5 Re-autolabel | Chờ P5-4 |
| K6 Vòng đời model trên web | Đạt |
| K7 Thống kê | API có từ P4-1; giao diện chờ P4-3 |
| K8 Ba người cùng lúc | Đạt với 3 phiên cùng một tài khoản; chưa thử 3 tài khoản |
| K9 User thường | Đạt |
| K10 Hai app cùng trình duyệt | Tên cookie đã tách; **chưa** đăng nhập thật cả hai |
| K11 Hai app cùng dùng GPU | **Chưa** thử, vì CVAT cũ đang phục vụ |
| K12 Dùng 30 phút | **Chưa** |

## Vấn đề đã biết
- Hoàn tác autolabel mới có ở API, chưa có nút (đã thêm vào P5-4).
- Nút "+" ở trang project bị bóp hẹp ở cửa sổ rộng 1440 (đã thêm vào P5-5).
- SAM kiểu cũ không dùng được cho tới khi xong P7-2.
- Tag không lưu điểm tin cậy.
- File zip hỏng ở trang Import mất khoảng 60 giây mới báo lỗi.
- Một test của AI engine từng lỗi 1 lần rồi đạt 7 lần; chưa rõ nguyên nhân.
- `deploy.sh --rollback` chưa chạy thật trên server; phần khôi phục database đã thử trên máy dev.
- Chưa bật backup hằng ngày bằng cron; mẫu có trong [van-hanh.md](van-hanh.md).
- Ai vào được địa chỉ app cũng tự đăng ký tài khoản được, với quyền user thường. Cần bạn quyết có khoá đăng ký không.

## Dữ liệu thử cần dọn khi xong
Trên app mới: tài khoản `atinlabel_qc` (admin) và `atinlabel_qc_user`; project "QC Dự án cũ" kèm preset; các task tên QC; model `qc_model_yolo26_person`. Không đụng `atin_project` và các tài khoản khác.

## Làm tiếp cho đúng
- Tối đa 2–3 phiên agy cùng lúc, một việc nặng (build giao diện) mỗi lần: máy 16 GB RAM từng thiếu và làm treo phiên agy.
- Quota Gemini: 5 giờ cấp lại 02:58 ngày 28/12; tuần còn 74% lúc 22:58, cấp lại 21:55 ngày 03/01. Nhóm Claude/GPT hết tới ngày 03/01.
- Server có người dùng thật: chỉ thử trên dữ liệu QC, chỉ cập nhật khi không có ai đang làm.
- Script kiểm tra: [dev/qc/README.md](../dev/qc/README.md).
