# 07. Phase 7: AI nâng cao

Làm sau khi team đã dùng bản đầu. Thứ tự có thể đổi theo góp ý của team.

## 7.1 Chạy hàng loạt
Chọn nhiều task hoặc job → một hộp thoại → xếp hàng tất cả. Bảng tiến độ chung, huỷ từng lượt, chạy lại riêng `failed_frames` (3.6). Tuỳ chọn chỉ chạy frame chưa có nhãn.

## 7.2 SAM 2: bấm là ra mask (C8)
- Thêm loại `interactor` vào Model Hub, trả định dạng CVAT đã hiểu (`shapes` dạng `mask` hoặc `polygon`).
- Tách bước mã hoá ảnh (nặng) và giải mã điểm bấm (nhẹ). Cache embedding theo task + frame + model, LRU có giới hạn, để lần bấm sau nhanh hơn.
- Giới hạn VRAM chung với detector trên A4000 16 GB. Đo VRAM trước khi chọn cỡ model.
- Interactor hiện gửi lại cả ảnh mỗi lần bấm: gửi khoá frame trước, hub báo thiếu thì mới gửi ảnh.

**Nghiệm thu:** lần bấm thứ hai trên cùng frame không chạy lại bước mã hoá. Thử điểm dương, điểm âm, hộp.

## 7.3 Tìm bằng chữ
Backend **đã** nhận `text_prompts` (`lambda_manager/views.py:518`), nhưng UI chưa có ô nhập. Làm: ô nhập chữ ("person with helmet") + một model open-vocabulary (YOLO-World hoặc Grounding DINO) → box → người dùng gán nhãn. Hữu ích để khởi động dự án chưa có model riêng.

## 7.4 Để sau
- **Track bằng SAM 2 trên video:** state nặng, cần thiết kế riêng cho giao thức tracker của CVAT.
- **Vòng lặp học:** nhãn đã duyệt → export → huấn luyện → model mới vào hub.
- **So sánh hai model** trên cùng tập ảnh.

**Giấy phép:** Ultralytics YOLO dùng AGPL-3.0 hoặc giấy phép thương mại. Nếu sản phẩm được cung cấp ra ngoài công ty, cần kiểm tra trước. Kiểm tra giấy phép của mỗi model mới trước khi thêm.
