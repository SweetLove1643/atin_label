# 03. Phase 2: Autolabel nhanh và an toàn

**Mục tiêu:** xử lý A1–A4, B1–B7, C2–C4.
**Chỉ tiêu:** từ 361–529 xuống **≤ 150 ms/frame** trên RTX A4000, 1080p, imgsz 1280. Đây là mục tiêu, chưa phải kết quả chứng minh được.
**File chính:** `cvat/apps/lambda_manager/views.py`, `model-hub/service/`

## 3.1 Không làm mất nhãn cũ (B1), làm đầu tiên
Trong `LambdaJob.__call__`, khi `cleanup=True`:
1. Chạy thử model trên frame hợp lệ đầu tiên. Lỗi thì dừng, **chưa xoá gì**.
2. Lưu bản chụp nhãn hiện tại (`get_job_data`/`get_task_data`) ra `DATA_ROOT/autolabel_backups/<task>/<job|all>-<timestamp>.json.gz`. Ghi file lỗi thì dừng.
3. Sau đó mới xoá và chạy.
4. Giữ 5 bản gần nhất cho mỗi task/job.

Việc chụp nhãn áp dụng cho **mọi** lượt chạy, kể cả khi không cleanup, để phục vụ nút Hoàn tác (6.3).

**Nghiệm thu:** test giả lập model lỗi ngay frame đầu: nhãn cũ còn nguyên. Test lỗi ở giữa: file chụp khôi phục được đúng nhãn cũ.

## 3.2 Đọc chunk một lần (A1)
- Tạo **một** `TaskFrameProvider` cho cả lượt, truyền vào `invoke()` → `_get_image()`/`_get_roi()` qua tham số tuỳ chọn `frame_provider=None`. Không truyền thì giữ hành vi cũ.
- Duyệt frame tăng dần. Gọi `unload()` trong `finally`.

**Nghiệm thu:** test đếm số lần `read_chunk`: 72 frame liên tiếp, chunk 36 thì đúng 2 lần.

## 3.3 Bỏ PNG cho frame video (A2)
- Với detector: frame là `av.VideoFrame` thì gửi BMP: không mất dữ liệu và gần như không tốn công nén (JPEG 95 làm lệch 4,2% số khung trên model thật, PNG mất khoảng 100 ms/frame). Ảnh gốc giữ nguyên byte, **không** nén lại.
- Không đổi `_av_frame_to_png_bytes` dùng chung (export và API đang dùng). Thêm lựa chọn riêng cho lambda.

**Nghiệm thu:** trên T2, số box chênh ≤ 1% và IoU trung bình của các cặp box khớp ≥ 0,98 so với PNG. Không đạt thì tăng quality hoặc dùng PNG mức nén 1, và ghi số đo.

## 3.4 Gọi thẳng AI engine, bỏ Nuclio (A3)
- Thay `LambdaGateway` bằng `AIEngineGateway` cùng giao diện `list`, `get`, `invoke`, đặt ở `lambda_manager/gateways.py`. Giữ đường dẫn `/api/lambda/...` để UI không phải đổi.
- Gửi ảnh nhị phân qua `/v1/models/{name}/predict-file` có sẵn; dùng lại kết nối HTTP; địa chỉ và API key lấy từ cấu hình.
- Engine trả metadata để dựng `LambdaFunction`. Lấy logic từ `nuclio_generator.py` rồi xoá file này cùng các script deploy Nuclio.
- `predict-file` đang là `async def` nhưng suy luận đồng bộ, sẽ chặn cả server: chuyển suy luận sang threadpool.
- Engine chết: danh sách model báo lỗi rõ, phần còn lại của app vẫn dùng được.

**Nghiệm thu:** cùng ảnh, cùng model, kết quả khớp với gọi engine trực tiếp. Test của `lambda_manager` đạt sau khi cập nhật mock.

## 3.5 Gối đầu request (A4)
- Tách `invoke()` thành ba bước: `prepare` (DB, đọc ảnh), `infer` (chỉ HTTP), `postprocess` (DB).
- Luồng chính làm `prepare`, `postprocess`, lưu DB. `ThreadPoolExecutor` **chỉ** làm `infer`, nên không chia sẻ kết nối Django giữa các thread.
- Cửa sổ tối đa `CVAT_AUTOLABEL_CONCURRENCY` (mặc định 3); ghi kết quả đúng thứ tự frame.
- Hub giải mã ảnh trước khi vào khoá GPU (hiện đã đúng), nên các request giải mã song song.

**Nghiệm thu:** đo mức 1, 2, 3, 4 và chọn mặc định theo số đo. Kết quả ở mức 1 và 3 giống hệt nhau. RAM worker không tăng dần theo số frame.

## 3.6 Chịu lỗi và chạy theo job (B2, B3, B5, B6)
- Lỗi mạng, timeout, 5xx: thử lại 2 lần. Vẫn lỗi thì ghi frame vào `failed_frames` và đi tiếp. Dừng khi 10 frame liên tiếp lỗi. Lỗi 4xx dừng ngay.
- Request ID theo job khi chạy job (`RequestTarget.JOB`). Chặn chạy đồng thời task và job con của nó; cho phép hai job khác nhau. Rà soát `redis_handler/serializers.py:81` và UI vì đang giả định target là task.
- Tiến độ = số frame đã xử lý / số frame phải xử lý.
- Dùng `threshold is not None`.
- Lưu mỗi 100 frame **đã xử lý**, thay cho `frame % 100`.

**Nghiệm thu:** test cho từng ý. Job gồm frame 750–999 bắt đầu ở 0%, kết thúc ở 100%.

## 3.7 Phản hồi nhanh trên UI (B7)
`cvat-core/src/lambda-manager.ts`: hỏi trạng thái mỗi 2 giây khi chạy, 5 giây khi xếp hàng. Hiển thị số frame xong, tốc độ, số frame lỗi. Trang đang ẩn thì giãn ra 15 giây.

## 3.8 Model Hub ổn định khi nhiều request (C2–C4)
- Đếm số request đang dùng mỗi engine; chỉ `close()` khi về 0.
- Nạp model dưới khoá riêng của model đó, không giữ khoá chung.
- Chữ ký cache gồm cả mtime và kích thước file weight (C6).
- Không mở cổng engine ra ngoài mạng Docker. Luôn có API key, do `deploy.sh` sinh ngẫu nhiên.
- Tự nhả model sau một thời gian rảnh, để nhường VRAM cho CVAT cũ đang dùng chung GPU.

**Nghiệm thu:** test 3 model, `max_models=2`, 20 thread gọi ngẫu nhiên: không lỗi, không deadlock.

## Cổng ra Phase 2
- [ ] Bảng trước/sau cho T1, T2, tách từng bước
- [ ] Số box và nhãn khớp bản cũ trong dung sai 3.3
- [ ] 3 người chạy autolabel cùng lúc trên 3 task: đều xong, không lẫn nhãn; ghi thời gian chờ từng người
- [ ] Đo tốc độ trên server có GPU (D4); chưa có số thì ghi "chưa kiểm chứng", không ghi đạt
