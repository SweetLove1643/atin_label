# 00. Kết quả review source CVAT hiện tại

**Phạm vi:** đọc sâu `model-hub`, `lambda_manager`, đường đọc frame, tải frame ở frontend, canvas, compose. Các phần khác chỉ khảo sát cấu trúc.
**Chưa làm được:** chạy ứng dụng hay profile trên trình duyệt (Docker trên máy này đang tắt, không có Node.js, không kết nối server).

Độ chắc chắn: **[Đo]** có số liệu · **[Code]** đọc thấy trực tiếp trong code · **[Giả thuyết]** cần profile ở Phase 0.

## 1. Autolabel chậm

### Số đo từ `model-hub/logs` (07–17/12/2026, RTX A4000, ảnh 1920×1080, imgsz 1280)

| Đại lượng | Giá trị |
| :-- | --: |
| Model xử lý (trung vị) | 33,7 ms |
| Trọn request tại Model Hub (trung vị) | 100,2 ms |
| Cả vòng khi chạy hàng loạt, 12 lượt | **361–529 ms/frame** |

Khoảng 260–430 ms/frame nằm **ngoài** Model Hub. Đổi GPU hay model nhẹ hơn gần như không giúp gì.

| Mã | Vấn đề | Vị trí | Mức |
| :-- | :-- | :-- | :-- |
| A1 | Mỗi frame tạo `TaskFrameProvider` mới nên mất cache: tải lại cả chunk rồi duyệt từ đầu chunk tới frame cần lấy. Chunk 36 frame thì trung bình duyệt khoảng 18 frame để lấy 1 | `cvat/apps/lambda_manager/views.py:719`, `media_io/frame_provider.py:67`, `media_extractors.py:162` | [Code] |
| A2 | Frame lấy từ chunk video bị nén PNG. Thử trên máy này với ảnh 1080p tổng hợp: PNG nén 229 ms + giải nén 66 ms; JPEG q95 là 10 + 15 ms | `frame_provider.py:137` | [Code] cho hành vi, [Giả thuyết] rằng task của bạn dùng chunk video |
| A3 | Hai chặng Nuclio, ảnh base64, JSON được parse và dựng lại ở proxy | `lambda_manager/views.py:140`, `nuclio_functions/*/main.py` | [Code] |
| A4 | Tuần tự: GPU chờ trong lúc CPU đọc ảnh | `lambda_manager/views.py:1080` | [Code] |

Tỷ lệ đóng góp của A1–A4 **chưa đo riêng**; task 0.6 sẽ đo.

## 2. Autolabel sai hoặc có rủi ro

| Mã | Mức | Vấn đề | Vị trí |
| :-- | :-- | :-- | :-- |
| B1 | **Nghiêm trọng** | Cleanup xoá nhãn trước khi chạy model; model lỗi là mất nhãn | `lambda_manager/views.py:1258` |
| B2 | Cao | Một frame lỗi làm hỏng cả lượt; không retry, không chạy tiếp được | `views.py:1084` |
| B3 | Cao | Khoá theo task: không thể autolabel hai job của cùng task đồng thời (trả 409) | `views.py:762` |
| B4 | Cao | Độ tin cậy của model bị bỏ, dù `LabeledShape` đã có cột `score` | `views.py:883`, `engine/models.py:1674` |
| B5 | Vừa | Tiến độ sai khi chạy một job: chia cho kích thước cả task | `views.py:1098` |
| B6 | Vừa | Threshold = 0 bị coi là không nhập (`if threshold:`) | `views.py:333` |
| B7 | Vừa | UI hỏi trạng thái mỗi 10 giây, khi đang xếp hàng là 30 giây | `cvat-core/src/lambda-manager.ts:161` |

## 3. Model Hub

Nền tốt: cấu trúc rõ, có registry, loader, cache, test. Kết quả chạy test trên máy này: **64 đạt, 2 lỗi, 1 bỏ qua**. Cả 2 lỗi do tìm model `model_yolo26_person_detection` không còn trong registry.

| Mã | Mức | Vấn đề | Vị trí |
| :-- | :-- | :-- | :-- |
| C1 | Cao | Thêm/xoá model phải SSH, chạy script, build container Nuclio. API không có thêm/sửa/xoá | `service/app.py` |
| C2 | Cao | Cổng 8081 mở ra mạng, mặc định không có API key | `.env.example`, `docker-compose.yml` |
| C3 | Cao | Model có thể bị đóng khi request khác sắp dùng: `run_locked` lấy engine rồi mới chờ khoá GPU | `service/runtime.py:169` |
| C4 | Vừa | Nạp model giữ khoá chung, chặn cả model đã sẵn sàng | `service/runtime.py:88` |
| C5 | Vừa | Preload sai tên model, lỗi ở cả 5 lần khởi động trong log, nên lần gọi đầu bị chậm | `.env.example` (`MODEL_HUB_PRELOAD_MODELS`) |
| C6 | Vừa | Thay file weight cùng tên không tự nạp lại | `runtime.py:23` |
| C7 | Thấp | Khoảng 94% dòng log chính là `/health` | `service/app.py` |
| C8 | Thiếu | Chỉ có detector, chưa có interactor (SAM) hay tracker | `adapters/cvat/` |

Lưu ý bảo mật: file `.pt`/`.pth` có thể chạy mã tuỳ ý khi nạp. Upload qua web phải **chỉ dành cho admin**.

## 4. Editor lag

| Mã | Vấn đề | Vị trí | Mức |
| :-- | :-- | :-- | :-- |
| D1 | Server nén gzip cả chunk ảnh/video vốn đã nén. Đo bằng dữ liệu ngẫu nhiên: **103 ms cho 4 MB, 461 ms cho 18 MB** mỗi lần tải | `settings/base.py:254`, `engine/views.py:776` | [Code] + [Đo] |
| D2 | Chỉ tải trước chunk kế khi đã qua nửa chunk và đi tới liên tục; đi lùi không tải trước | `cvat-core/src/frames.ts:419` | [Code] |
| D3 | Mỗi lần chỉ có 1 yêu cầu chunk; nhảy frame phải chờ yêu cầu cũ xong | `frames.ts` (`activeChunkRequest`) | [Code] |
| D4 | Mỗi nấc zoom cập nhật mọi shape và vị trí chữ (có `getBBox`, buộc trình duyệt tính lại layout) | `canvasView.ts:883`, `:4405` | [Code], mức ảnh hưởng là [Giả thuyết] |
| D5 | So object cũ/mới bằng `includes` trong vòng lặp: O(n²) | `canvasView.ts:1097` | [Code], chỉ đáng kể khi nhiều object |
| D6 | Không route nào được tách bundle: mở trang nào cũng tải cả editor, 3D, audio, quality | `cvat-app.tsx:558`, `webpack.config.js` | [Code] |
| D7 | Static cache đang tắt: chunk hết hạn sau 1 ngày phải tạo lại | `docker-compose.yml`, `settings/base.py:638` | [Code] |
| D8 | API chỉ có 2 tiến trình uvicorn | `docker-compose.yml` (`NUMPROCS: 2`) | [Code] |

## 5. Phần thừa và rủi ro dự án

| Mã | Vấn đề | Đề xuất |
| :-- | :-- | :-- |
| E1 | **Thư mục không phải git repo**: AI sửa code mà không có đường lùi | Làm đầu tiên |
| E2 | `quan/`: 808 MB, tự sao chép lồng 16 tầng | **Đã xoá** sau khi so từng file |
| E3 | Hai file `nuctl` tổng 156 MB, `site/` 105 MB | Loại khỏi git/Docker |
| E4 | 18 service trong compose, chưa kể Nuclio và proxy; ClickHouse, Vector, Grafana chỉ phục vụ analytics | Gỡ (2.5) |
| E5 | `webhooks`, `quality_control`, `consensus`, `events` import chéo nhau và vào `engine` | Gỡ theo đúng thứ tự (2.3); giữ `events` |
| E6 | `docker-compose.yml` trỏ cứng vào dữ liệu thật | App mới có compose và dữ liệu riêng (2.2) |

## 6. Đã cân nhắc và loại bỏ

- **Viết lại frontend hoặc backend:** khoảng 144.000 dòng TypeScript, cộng các định dạng export. Công sức rất lớn mà team không thấy khác biệt.
- **Đổi canvas SVG sang WebGL:** `canvasView.ts` riêng nó đã 5.142 dòng. Sửa đúng điểm nóng trước, đo lại rồi mới tính.
- **Nâng cấp đè lên CVAT đang chạy:** đụng dữ liệu thật của team và phải dừng dịch vụ. App riêng tránh được cả hai.

Gỡ module giúp source gọn, ít container, ít RAM, nhưng **không** trực tiếp làm autolabel hay editor nhanh hơn; việc đó thuộc Phase 2 và 5.
