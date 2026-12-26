# Hướng dẫn sử dụng Model Hub & Auto Labeling trên CVAT (Dành cho Annotator)

Tài liệu này hướng dẫn team gán nhãn cách **đặt tên model chuẩn**, **thêm model mới chỉ bằng 1 lệnh** (không cần `cd`), và sử dụng **Auto Labeling** trực tiếp trên giao diện Web CVAT.

> **Cảnh báo bảo mật — Chỉ tải lên file tin cậy (Only trusted files may be uploaded):**
> File checkpoint PyTorch / Ultralytics (`.pt`, `.pth`) sử dụng định dạng `pickle` và **có thể thực thi mã bất kỳ khi nạp**. **Chỉ được phép upload/đăng ký các file weight đáng tin cậy** từ nguồn nội bộ đã kiểm soát. Việc kiểm tra (inspect) file trong subprocess riêng có giới hạn thời gian và bộ nhớ nhằm bảo vệ dịch vụ khỏi file hỏng/treo/tràn RAM, không phải sandbox bảo mật cho file không đáng tin cậy.

---

## Phần 1 — Quy chế đặt tên model chuẩn (Bắt buộc)

**Tất cả model mới** phải đặt tên theo định dạng:

```text
<ten_du_an>_model_<loai_model>_<chuc_nang>.<ext>
```

**Quy tắc:**
- Chỉ dùng **chữ thường không dấu (`a-z`)**, **số (`0-9`)**, và dấu gạch dưới **`_`** (không dùng dấu cách, dấu `-`, hay tiếng Việt có dấu).
- `<ten_du_an>`: tên dự án viết ngắn gọn (vd: `atin`, `kho`, `giaothong`).
- `<loai_model>`: kiến trúc model viết liền (vd: `yolo26`, `yolov8`, `yolov8seg`, `yolo11`, `onnx`, `frcnn`).
- `<chuc_nang>`: nhiệm vụ của model (vd: `person_detection`, `xe_detection`, `box_seg`, `defect_detection`).
- Độ dài nên **<= 55 ký tự**.

| Đúng chuẩn ✅ | Sai chuẩn ❌ | Lý do sai |
| :--- | :--- | :--- |
| `atin_model_yolo26_person_detection.pt` | `best.pt` | Không biết của dự án nào, chức năng gì |
| `kho_model_yolov8seg_box_seg.pt` | `Kho-Model_YoloV8.pt` | Có chữ hoa và dấu `-` |
| `giaothong_model_onnx_vehicle_detection.onnx` | `giao thông xe.onnx` | Có dấu tiếng Việt và khoảng trắng |
| `nhamay_model_frcnn_defect_detection.pth` | `model_defect.pth` | Thiếu `<ten_du_an>` và `<loai_model>` |

---

## Phần 2 — Thêm hoặc cập nhật Model mới (Chỉ 1 lệnh)

### Trường hợp A: Bạn chỉ dùng Web CVAT (không SSH vào server)
Hãy gửi cho Owner/Admin:
1. File weight (`.pt`, `.onnx`, hoặc `.pth`).
2. Tên dự án, loại model, chức năng theo quy chế ở **Phần 1**.
3. Kích thước ảnh train (`imgsz`, vd `640`, `1280`, hoặc `736x1280`) và ngưỡng tin cậy (`conf`, vd `0.35`).
4. Danh sách nhãn đúng thứ tự class ID (vd: `0: person`, `1: shadow`) — **nên đặt tên nhãn trùng với tên nhãn trong Task CVAT**.

---

### Trường hợp B: Bạn SSH lên server để tự thêm model (không cần `cd`)

**Bước 1:** SSH vào server:
```bash
ssh atin@192.168.1.183
```

**Bước 2:** Chạy script theo đường dẫn tuyệt đối (từ bất kỳ thư mục nào):

#### Cách dễ nhất — Chế độ hỏi đáp từng bước (`-i`):
```bash
python3 /home/atin/cvat/model-hub/scripts/add_model.py -i
```
*(Script sẽ tự hỏi lần lượt đường dẫn file weight, tên dự án, loại model, chức năng, `imgsz`, `conf`, `device`... rồi tự copy file, đăng ký và đẩy lên Web CVAT.)*

#### Hoặc chạy 1 dòng trực tiếp:

- **YOLO Detection (`.pt`):**
  ```bash
  python3 /home/atin/cvat/model-hub/scripts/add_model.py \
    --weights /duong/dan/toi/best.pt \
    --project atin \
    --arch yolo26 \
    --purpose person_detection \
    --imgsz 1280 \
    --conf 0.35 \
    --device 0
  ```

- **YOLO Instance Segmentation (`.pt`, hỗ trợ ảnh chữ nhật `HxW`):**
  ```bash
  python3 /home/atin/cvat/model-hub/scripts/add_model.py \
    --weights /duong/dan/toi/best_seg.pt \
    --project kho \
    --arch yolov8seg \
    --purpose box_seg \
    --imgsz 736x1280 \
    --conf 0.35 \
    --device 0
  ```

- **ONNX (`.onnx`):**
  ```bash
  python3 /home/atin/cvat/model-hub/scripts/add_model.py \
    --weights /duong/dan/toi/model.onnx \
    --project giaothong \
    --arch yolo26 \
    --purpose vehicle_detection \
    --preset yolo_e2e \
    --labels person,car,motorbike \
    --imgsz 640 --conf 0.35 --device 0
  ```

- **PyTorch (`.pth`):** *(dùng preset `torchvision_det` / `torchvision_seg` / `torchscript`, hoặc `custom` kèm `--plugin`)*
  ```bash
  python3 /home/atin/cvat/model-hub/scripts/add_model.py \
    --weights /duong/dan/toi/model.pth \
    --project nhamay \
    --arch resnet50 \
    --purpose defect_detection \
    --preset custom \
    --plugin loaders.custom.my_model \
    --labels defect,ok \
    --imgsz 640 --conf 0.35 --device 0
  ```

- **Cập nhật lại weight mới cho model đã có (`--overwrite`):**
  ```bash
  python3 /home/atin/cvat/model-hub/scripts/add_model.py \
    --weights /duong/dan/toi/best_new.pt \
    --name atin_model_yolo26_person_detection \
    --imgsz 1280 --conf 0.35 --device 0 \
    --overwrite
  ```

#### Bảng tham số thường dùng:

| Tham số | Ý nghĩa |
| :--- | :--- |
| `--weights` | Đường dẫn file weight gốc ở bất kỳ đâu trên máy |
| `--project`, `--arch`, `--purpose` | Tự ghép thành tên chuẩn `<project>_model_<arch>_<purpose>` |
| `--name` | Đặt tên trực tiếp (phải đúng chuẩn, trừ khi thêm `--allow-custom-name`) |
| `--imgsz` | Kích thước ảnh predict (`640`, `1280`, hoặc `736x1280`) |
| `--conf`, `--iou`, `--device` | Ngưỡng confidence, IoU, GPU/CPU mặc định (`0` hoặc `cpu`) |
| `--labels` | Nhãn cách nhau dấu `,` hoặc đường dẫn file `.txt` / `.json` (bắt buộc nếu `.onnx`/`.pth` không tự có nhãn) |
| `--display-name` | Tên hiển thị đẹp trên menu CVAT |
| `--move` | Di chuyển file vào `models/` thay vì copy giữ file gốc |
| `--overwrite` | Ghi đè nếu model đã tồn tại + tự reload cache server |
| `--no-deploy` | Chỉ copy & đăng ký, chưa đẩy lên Nuclio/CVAT |
| `--dry-run` | Chạy thử để kiểm tra tên model & lệnh sẽ chạy mà không sửa file nào |

---

## Phần 3 — Xóa / gỡ model khi không còn dùng (không cần `cd`)

Script `remove_model.py` sẽ tự gỡ model khỏi giao diện CVAT, xóa container/image proxy dư thừa và xóa khỏi danh sách quản lý (**mặc định vẫn giữ lại file weight** để an toàn):

```bash
# Cách dễ nhất: xem danh sách model đang có và chọn để gỡ/xóa
python3 /home/atin/cvat/model-hub/scripts/remove_model.py -i

# Gỡ khỏi CVAT UI + xóa khỏi danh sách (GIỮ NGUYÊN file weight gốc):
python3 /home/atin/cvat/model-hub/scripts/remove_model.py --model <ten_model>

# Chỉ ẩn tạm khỏi menu CVAT UI (giữ nguyên danh sách & file weight):
python3 /home/atin/cvat/model-hub/scripts/remove_model.py --model <ten_model> --keep-registry

# Chạy thử xem trước không xóa thật:
python3 /home/atin/cvat/model-hub/scripts/remove_model.py --model <ten_model> --dry-run
```

> **Lưu ý:** Chỉ thêm `--delete-weights --yes` khi bạn **chắc chắn muốn xóa vĩnh viễn file weight** (nên hỏi ý kiến Owner trước). Sau khi xóa xong, nhấn `F5` trên Web CVAT để làm mới danh sách AI Models.

---

## Phần 4 — Cách Auto Labeling trên Web CVAT

Truy cập Web CVAT (`http://192.168.1.183:8080`) và nhấn `F5` sau khi vừa thêm model mới.

### Cách 1: Tự động gán nhãn cả Task / Job (chạy hàng loạt rồi review 1 lần)

1. Ở danh sách **Tasks** hoặc **Jobs**, bấm nút **Actions** (biểu tượng `⋮`) ở Task/Job cần gán nhãn → chọn **Automatic annotation**.
2. Ở mục **Model**, chọn model bạn muốn dùng (ví dụ: `atin_model_yolo26_person_detection`).
3. Kiểm tra bảng **Labels mapping**:
   - Nếu tên nhãn của Model trùng với tên nhãn của Task (vd `person` → `person`), CVAT sẽ tự nối sẵn.
   - Nếu tên khác nhau, nối thủ công hoặc bỏ qua nhãn không dùng.
4. *(Tùy chọn)* Nhập **Threshold** (ngưỡng lọc độ tự tin, vd `0.35` – `0.5`).
5. **Cẩn thận với `Clean old annotations`:** tắt nếu muốn giữ nhãn cũ; chỉ bật khi muốn thay thế toàn bộ nhãn trong Job/Task.
6. Bấm **Annotate**, chờ chạy xong, rồi mở Job kiểm tra/sửa và bấm **Save** (`Ctrl + S`).

### Cách 2: Tự động gán nhãn từng ảnh khi đang mở màn hình gán nhãn

1. Mở Job cần gán nhãn.
2. Trên thanh công cụ bên trái, bấm biểu tượng **AI Tools** (cây đũa thần) → tab **Detectors**.
3. Chọn **Model** cần chạy (Detection ra `rectangle`, Segmentation ra `polygon`), kiểm tra **Label mapping**.
4. Chỉnh **Threshold** nếu cần → bấm **Annotate**.
5. Chờ 1–2 giây để kết quả hiện lên → chỉnh sửa lại box/polygon thừa thiếu → chuyển frame (`F` / `D`) và **Save** (`Ctrl + S`).

---

## Phần 5 — Mẹo chỉnh Threshold & review nhanh

| Tình huống gặp phải | Cách xử lý |
| :--- | :--- |
| **Model vẽ thiếu đối tượng** (bị sót người/vật mờ, nhỏ) | **Giảm** `Threshold` xuống (vd từ `0.5` xuống `0.25` hoặc `0.30`). |
| **Model vẽ quá nhiều khung rác / nhận nhầm** | **Tăng** `Threshold` lên (vd từ `0.25` lên `0.45` hoặc `0.55`). |
| **Model segmentation vẽ polygon hơi nhiều đỉnh** | Dùng công cụ chỉnh điểm trên CVAT hoặc báo Owner điều chỉnh `--polygon-epsilon`. |
| **Nhãn không xuất hiện dù model chạy xong** | Kiểm tra lại bước **Labels mapping** xem nhãn của model đã được nối sang nhãn trong Task chưa. |

---

## Phần 6 — Gặp lỗi thì làm thế nào?

- **Không thấy model mới trong danh sách CVAT:** thử F5 / `Ctrl + Shift + R` trình duyệt; nếu vẫn chưa có, báo Owner kiểm tra.
- **Bấm Annotate bị báo lỗi đỏ hoặc Timeout:**
  - Nếu là lần đầu gọi model sau khi khởi động lại server, đợi khoảng 5–10 giây rồi bấm **Annotate** lại.
  - Nếu vẫn lỗi, chụp ảnh thông báo lỗi và gửi cho Owner kèm **tên model**, **Task/Job ID**, và **số frame** đang mở để kiểm tra `logs/model-hub-error.log`.
