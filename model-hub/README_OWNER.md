# CVAT Model Hub — Tài liệu Quản trị (Owner)

> **Dành cho Annotator (người gán nhãn trên CVAT):** xem hướng dẫn sử dụng chi tiết tại [README.md](README.md).

Model Hub tập trung cho CVAT self-host (`192.168.1.183`), hỗ trợ Ultralytics YOLO (Detection & Segmentation), ONNX Runtime (`.onnx`), và PyTorch (`.pth` / TorchScript / torchvision / custom plugin).

> **Cảnh báo bảo mật — Chỉ upload file tin cậy (Only trusted files may be uploaded):**
> Các file `.pt` / `.pth` có thể thực thi code khi được load (do PyTorch/pickle deserialization). **Chỉ được phép tải lên các file weight đáng tin cậy (trusted files only).** Model Hub inspect file trong một subprocess ngắn hạn có giới hạn timeout (`MODEL_HUB_INSPECT_TIMEOUT_SECONDS`) và giới hạn RAM (`MODEL_HUB_INSPECT_MEMORY_MB`) để file hỏng hoặc quá nặng không làm sập server, không thay thế việc kiểm soát nguồn gốc file.

---

## 1. Kiến trúc tổng quan

```text
CVAT Web UI (http://192.168.1.183:8080)
  ├── Actions -> Automatic annotation (chạy toàn bộ Task/Job)
  └── AI Tools -> Detectors -> Annotate (chạy từng frame đang mở)
         │
         ▼ (CVAT Backend AIEngineGateway gọi trực tiếp qua mạng Docker nội bộ)
Model Hub FastAPI Server (`http://ai-engine:8081`)
  ├── Cấu hình tập trung: `.env` (1 file duy nhất cho Docker & FastAPI)
  ├── LRU ModelCache (giữ model trên GPU, tránh reload mỗi frame)
  ├── Loaders: ultralytics (.pt/.onnx) | onnx (.onnx) | pytorch (.pth)
  ├── Logs: logs/model-hub.log + logs/model-hub-error.log (tự xoay vòng)
  └── Registry: ${MODEL_HUB_REGISTRY_FILE} (mặc định registry/models.json) + models/
```

---

## 2. Cấu hình tập trung trong `.env`

Mọi thông số (port, GPU, mạng Docker, preload, API key...) chỉ cần chỉnh tại **1 nơi duy nhất là file `.env`** (copy từ `.env.example`):

| Biến trong `.env` | Mặc định | Ý nghĩa |
| :--- | :--- | :--- |
| `MODEL_HUB_PORT` | `8081` | Port chạy Model Hub (dùng đồng nhất cả host, bên trong container và `HEALTHCHECK`) |
| `MODEL_HUB_CONTAINER_NAME` | `cvat_model_hub` | Tên container & hostname nội bộ Docker |
| `MODEL_HUB_REGISTRY_FILE` | *(trống -> `registry/models.json`)* | Đường dẫn file JSON registry (trỏ vào volume dữ liệu để giữ nguyên khi thay container) |
| `MODEL_HUB_MAX_MODELS` | `2` | Số model giữ đồng thời trong VRAM/RAM |
| `MODEL_HUB_DEVICE` | `0` | GPU index (`0`) hoặc `cpu` |
| `MODEL_HUB_PRELOAD_MODELS` | *(trống)* | Danh sách model load sẵn khi container khởi động (cách nhau dấu `,`) |
| `MODEL_HUB_API_KEY` | *(trống)* | Secret `X-API-Key` bảo vệ `/v1/*` (bắt buộc trừ khi `MODEL_HUB_ALLOW_NO_KEY=1`) |
| `CVAT_URL` | `http://192.168.1.183:8080` | URL CVAT dùng cho CLI `annotate_cvat.py` |
| `CVAT_NETWORK` | `cvat_cvat` | Tên mạng Docker đang chạy CVAT |
| `MODEL_HUB_MAX_UPLOAD_MB` | `1024` | Giới hạn dung lượng upload tối đa (MB) cho `POST /v1/uploads` |
| `MODEL_HUB_STAGING_TTL_SECONDS` | `86400` | Thời gian giữ file tạm trong `models/.staging/` trước khi tự dọn (giây, mặc định 24h) |
| `MODEL_HUB_INSPECT_TIMEOUT_SECONDS` | `120` | Timeout (giây) cho subprocess đọc metadata file weight |
| `MODEL_HUB_INSPECT_MEMORY_MB` | `2048` | Giới hạn bộ nhớ (MB) cho subprocess inspect file `.pt`/`.onnx`/`.pth` |

> **Khi muốn đổi `MODEL_HUB_PORT` (vd sang `8082`):**
> 1. Sửa `MODEL_HUB_PORT=8082` trong `.env`.
> 2. Chạy `docker compose up -d` (không cần `--build` lại image).

---

## 3. Khởi chạy lần đầu trên server Linux (`192.168.1.183`)

### Cách 1 (Khuyên dùng): Chạy bằng Docker Compose

1. Kiểm tra tên mạng Docker mà CVAT đang dùng (thường là `cvat_cvat`):
```bash
docker network ls | grep cvat
```

2. Tạo `.env` từ mẫu:
```bash
cd /home/atin/cvat/model-hub
[ -f .env ] || cp .env.example .env
# Chỉnh .env nếu cần đổi MODEL_HUB_PORT, CVAT_NETWORK hoặc MODEL_HUB_PRELOAD_MODELS
```

3. Build và khởi chạy container:
```bash
docker compose up -d --build
curl http://127.0.0.1:8081/health
```
> Nếu server không có GPU hoặc chưa cài NVIDIA Container Toolkit: comment block `deploy:` trong `docker-compose.yml` và đặt `MODEL_HUB_DEVICE=cpu`, `INSTALL_ONNX=cpu` trong `.env`.

---

### Cách 2 (Dự phòng): Chạy trực tiếp trên Host bằng Conda env `cvat_model_hub`

```bash
conda create -n cvat_model_hub python=3.11 -y
conda activate cvat_model_hub

# Cài PyTorch đúng bản CUDA trên server (vd CUDA 12.1)
pip install torch torchvision --index-url https://download.pytorch.org/whl/cu121
pip install ultralytics onnxruntime-gpu opencv-python-headless
pip install -r /home/atin/cvat/model-hub/requirements.txt

cd /home/atin/cvat/model-hub
python -m scripts.serve
```
*(Script `scripts.serve` tự đọc `.env`; nếu cài thành systemd service, dùng mẫu `deploy/model-hub.service.example`.)*

---

## 4. Đăng ký model cho CVAT

> Mọi file weight luôn đặt phẳng trực tiếp trong `/home/atin/cvat/model-hub/models/`.
>
> **Cách nhanh nhất (1 lệnh cho cả Annotator & Owner):** dùng `python3 -m scripts.add_model` (tự copy weight, chuẩn hóa tên `<du_an>_model_<loai>_<chuc_nang>` và đăng ký vào container). Xem hướng dẫn chi tiết ở [README.md](README.md); với model cũ không theo quy chuẩn tên (vd `model_yolo26_person_detection`), truyền thêm `--allow-custom-name`.

### A. YOLO Detection / Segmentation (`.pt`)
```bash
cd /home/atin/cvat/model-hub

# Detection:
docker compose exec model-hub python -m scripts.register_model --name model_yolo26_person_detection --conf 0.35 --device 0
# Segmentation:
docker compose exec model-hub python -m scripts.register_model --name my_yolo_seg --conf 0.35 --device 0
```

### B. ONNX (`.onnx`)
Hỗ trợ 4 preset: `yolo_det`, `yolo_e2e` (YOLO26/v10 NMS-free), `yolo_seg`, `yolo_e2e_seg`, hoặc `custom`:
```bash
docker compose exec model-hub python -m scripts.register_model \
  --name my_onnx_det \
  --framework onnx \
  --task detection \
  --labels person,vehicle \
  --preset yolo_e2e \
  --imgsz 640 --conf 0.35 --device 0
```

### C. PyTorch (`.pth` / TorchScript)
```bash
# torchvision preset:
docker compose exec model-hub python -m scripts.register_model \
  --name my_frcnn \
  --framework pytorch \
  --task detection \
  --weights my_frcnn.pth \
  --labels person,car \
  --preset torchvision_det \
  --loader-config '{"arch":"fasterrcnn_resnet50_fpn"}'

# Custom plugin (theo mẫu loaders/custom/example_plugin.py):
docker compose exec model-hub python -m scripts.register_model \
  --name my_custom_pth \
  --framework pytorch \
  --task detection \
  --weights my_custom_pth.pth \
  --labels defect,ok \
  --preset custom \
  --plugin loaders.custom.my_model
```

### D. Cập nhật model finetune mới (cùng tên) mà không cần restart container
```bash
# 1. Ghi đè file weight mới vào models/<tên_model>.pt
# 2. Cập nhật metadata (nếu có đổi nhãn/ngưỡng):
docker compose exec model-hub python -m scripts.register_model --name <tên_model> --overwrite --conf 0.35 --device 0
# 3. Xả cache để lần predict tiếp theo load weight mới:
curl -X POST http://127.0.0.1:8081/v1/models/reload -H "Content-Type: application/json" -d '{"model":"<tên_model>"}'
```

### E. Cấu hình kích thước ảnh (`imgsz`) riêng cho từng model trong `registry/models.json`
Mỗi model có thể đặt `imgsz` riêng (dạng số vuông như `640`, `1280` hoặc hình chữ nhật `[height, width]` như `[736, 1280]`). Khi chạy `register_model`, hệ thống tự đọc `imgsz` từ checkpoint `.pt`/`.onnx` (hoặc truyền qua `--imgsz`).

- Đổi nhanh qua CLI:
  ```bash
  python3 -m scripts.update_model --name model_yolo26_person_detection --imgsz 1280
  # Hoặc hình chữ nhật [height, width]:
  python3 -m scripts.update_model --name model_yolo26_person_detection --imgsz 736x1280
  ```
- Hoặc sửa trực tiếp trong `registry/models.json` tại `"defaults": {"imgsz": 1280}` (hoặc `[736, 1280]`). **Model Hub tự động hot-reload cấu hình mới ngay ở request tiếp theo mà không cần restart container Docker.**

---

## 5. Xóa / gỡ model khỏi CVAT & Model Hub

### Cách 1 (Khuyên dùng): 1 lệnh trọn gói bằng `remove_model.py` (không cần `cd`)

Script sẽ tự động thực hiện an toàn theo đúng thứ tự:
1. Xóa entry khỏi registry (**mặc định giữ nguyên file weight** trong `models/`).
2. Gọi `POST /v1/models/reload` để xả cache VRAM/RAM trên AI Engine.

```bash
# Chế độ hỏi đáp từng bước (từ bất kỳ thư mục nào sau khi `ssh atin@192.168.1.183`):
python3 /home/atin/cvat/model-hub/scripts/remove_model.py -i

# Gỡ khỏi danh sách registry (GIỮ NGUYÊN file weight trong models/):
python3 /home/atin/cvat/model-hub/scripts/remove_model.py --model <tên_model>

# Xóa SẠCH KỂ CẢ FILE WEIGHT trong models/ (bắt buộc kèm cả --delete-weights và --yes):
python3 /home/atin/cvat/model-hub/scripts/remove_model.py --model <tên_model> --delete-weights --yes

# Chạy thử xem trước không xóa thật:
python3 /home/atin/cvat/model-hub/scripts/remove_model.py --model <tên_model> --dry-run
```

> **Lưu ý an toàn:**
> - Chỉ dùng `--delete-weights --yes` khi chắc chắn không dùng lại checkpoint đó (hoặc đã backup).
> - Sau khi xóa xong, nhấn `F5` trên Web UI CVAT để làm mới danh sách AI Models.

### Cách 2: Chạy thủ công từng bước (khi cần xử lý riêng lẻ)

```bash
cd /home/atin/cvat/model-hub

# 1. Xả model khỏi cache GPU đang chạy
curl -X POST http://127.0.0.1:8081/v1/models/reload -H "X-API-Key: $MODEL_HUB_API_KEY" -H "Content-Type: application/json" -d '{"model":"<tên_model>"}'

# 2. Xóa khỏi registry (mặc định giữ file weight; thêm --delete-weights --yes để xóa luôn file)
python3 -m scripts.unregister_model --name <tên_model>
```

---

## 6. Xem Logs & Xử lý lỗi khi bấm Annotate

Mọi request, thời gian suy luận, và traceback lỗi đều ghi xoay vòng tại `logs/` (mount trực tiếp từ container ra host):

1. **Xem log Model Hub:**
```bash
tail -n 100 -f /home/atin/cvat/model-hub/logs/model-hub.log
tail -n 100 -f /home/atin/cvat/model-hub/logs/model-hub-error.log
docker compose logs -f ai_engine
```

2. **Xem log CVAT server / worker:**
```bash
docker compose logs -n 100 cvat_server | grep -i -E "lambda|ai_engine|error"
docker compose logs -n 100 cvat_worker_annotation
```

3. **Kiểm tra nhanh kết nối từ container CVAT sang AI Engine:**
```bash
docker compose exec cvat_server \
  python3 -c "import urllib.request; print(urllib.request.urlopen('http://ai-engine:8081/health', timeout=5).read().decode())"
```

4. **Nếu gặp lỗi `torch.cuda.is_available(): False` dù `device_count(): 1`:**
   - Nghĩa là container đã thấy GPU nhưng bản CUDA của PyTorch trong image mới hơn driver NVIDIA trên host.
   - Kiểm tra nhanh bằng 2 lệnh:
     ```bash
     nvidia-smi
     docker compose exec model-hub python -c "import torch; print(torch.__version__, torch.version.cuda); torch.cuda.init()"
     ```
   - Đổi `MODEL_HUB_BASE_IMAGE` trong `.env` cho khớp mức CUDA tối đa mà `nvidia-smi` hỗ trợ (vd `pytorch/pytorch:2.5.1-cuda12.1-cudnn9-runtime` hoặc `pytorch/pytorch:2.5.1-cuda11.8-cudnn9-runtime`), rồi chạy lại `docker compose up -d --build`.

5. **Nếu gặp `ModuleNotFoundError: No module named 'registry.manager'` khi chạy `docker exec cvat_model_hub ...`:**
   - Xảy ra khi sync code làm xóa/tạo lại thư mục `registry/` (hoặc `models/`) trong lúc container đang chạy khiến bind-mount bị lệch inode.
   - Kiểm tra & gắn lại mount bằng:
     ```bash
     cd /home/atin/cvat/model-hub
     docker exec cvat_model_hub ls -la /app/registry
     docker compose up -d --force-recreate
     ```
   - *(Mẹo sync: nên chép đè từng file khi sync lên server, tránh xóa cả thư mục `registry/` hoặc `models/` đang mount.)*

---

## 7. Auto-annotate Task/Job qua CLI (dự phòng)

```bash
docker compose exec model-hub python -m scripts.annotate_cvat \
  --job-id 12 \
  --model model_yolo26_person_detection \
  --username <cvat_user> --password <cvat_pass> \
  --conf 0.35 --device 0
```

---

## 8. Các lệnh quản trị khác

```bash
python3 -m scripts.list_models
python3 -m scripts.validate_model --all
docker compose exec model-hub python -m scripts.validate_model --model model_yolo26_person_detection --load
python3 -m scripts.update_model --name model_yolo26_person_detection --conf 0.40 --display-name "YOLO26 Person"
python3 -m scripts.remove_model --model old_model              # gỡ khỏi registry (giữ weight)
python3 -m scripts.unregister_model --name old_model          # chỉ xóa metadata trong registry
docker compose exec model-hub python -m scripts.predict --model model_yolo26_person_detection --input /app/outputs --recursive --jsonl
```

---

## 9. API Quản lý Model qua HTTP (`/v1/*`)

Tất cả endpoint `/v1/*` đều yêu cầu header `X-API-Key`. **Chỉ upload file tin cậy** (xem cảnh báo bảo mật ở đầu tài liệu).

| Method | Đường dẫn | Chức năng |
| :--- | :--- | :--- |
| `POST` | `/v1/uploads` | Upload stream weight vào `models/.staging/`, trả `upload_id`, `sha256`, `size_bytes` |
| `DELETE` | `/v1/uploads/{upload_id}` | Huỷ và xoá file tạm trong staging |
| `POST` | `/v1/uploads/{upload_id}/inspect` | Inspect framework, task, labels, `imgsz` trong subprocess cô lập (có timeout & memory limit) |
| `POST` | `/v1/models` | Đăng ký model mới từ `upload_id` và metadata (khởi tạo version `1`) |
| `GET` | `/v1/models` | Liệt kê model kèm `enabled`, `version`, `loaded`, `in_use` |
| `GET` | `/v1/models/{name}` | Chi tiết một model |
| `PATCH` | `/v1/models/{name}` | Cập nhật `display_name`, `description`, `conf`, `iou`, `imgsz`, `labels`, `enabled` |
| `DELETE` | `/v1/models/{name}` | Gỡ model (bị chặn `409` nếu đang có request chạy; `?delete_weights=true` chuyển weight vào `models/.trash/`) |
| `POST` | `/v1/models/{name}/load` | Nạp model vào cache VRAM/RAM |
| `POST` | `/v1/models/{name}/unload` | Nhả model khỏi cache và giải phóng bộ nhớ GPU |
| `GET` | `/v1/models/{name}/versions` | Xem lịch sử phiên bản (giữ tối đa 3 bản gần nhất) |
| `POST` | `/v1/models/{name}/weights` | Thay weight tạo version mới (trả `409` kèm diff nếu đổi nhãn mà chưa `confirm_label_change=true`) |
| `POST` | `/v1/models/{name}/rollback` | Quay lại phiên bản trước (hoặc chỉ định `version`) |
| `POST` | `/v1/models/{name}/encode` | Mã hoá ảnh 1 lần vào embedding cache cho model `interactor` (theo `frame_key`) |
| `POST` | `/v1/models/{name}/interact` | Giải mã điểm dương/âm/hộp từ embedding đã cache (`428` nếu miss) |
| `POST` | `/v1/models/{name}/interact-file` | Nhận ảnh + prompts trong 1 request khi chưa có embedding, tự cache cho các lần bấm sau |
| `GET` | `/v1/system` | Trạng thái GPU, VRAM, model đang nạp, embedding cache, dung lượng đĩa và giới hạn upload/inspect |

---

## 10. SAM 2 Interactor (Bấm điểm / vẽ hộp ra mask)

Model Hub hỗ trợ loại `interactor` (`framework: "sam2"`) với bước mã hoá ảnh (`encode_image`) tách khỏi bước giải mã điểm bấm (`decode_prompts`) và dùng chung bộ nhớ VRAM với các model detector trên GPU (như RTX A4000 16 GB).

### Giấy phép (Licence)
- **Mã nguồn SAM 2 (`facebookresearch/sam2`):** Apache License 2.0.
- **Trọng số SAM 2.1 (`sam2.1_hiera_*.pt`):** Apache License 2.0.
- **Mã tích hợp Model Hub / CVAT:** MIT License.

### Tải weight 1 lần (engine không tải lúc chạy)
Gói `sam2` và `clip` đã có trong image (commit cố định trong `Dockerfile`). Trên máy chủ, chạy script trong một container tạm của image engine, tại thư mục chứa `docker-compose.yml`:

```bash
# Danh sách model, giấy phép, SHA-256
docker compose run --rm --no-deps ai_engine python -m scripts.download_weights --list
# Tải, kiểm tra SHA-256 và đăng ký
docker compose run --rm --no-deps ai_engine python -m scripts.download_weights sam2-small text-small
# Kiểm tra lại, không dùng mạng
docker compose run --rm --no-deps ai_engine python -m scripts.download_weights --verify-only sam2-small text-small
```

File nằm ở `${ATINLABEL_DATA_DIR}/ai_engine/models`, registry ở `${ATINLABEL_DATA_DIR}/ai_engine/registry`. Không cần khởi động lại engine.

### Giới hạn cache & VRAM dùng chung trên RTX A4000 16 GB
- `MODEL_HUB_VRAM_FRACTION` (mặc định `0.4`): giới hạn tổng VRAM tiến trình PyTorch cho cả weights detector + weights SAM 2 + tensor embedding GPU đang cache.
- `MODEL_HUB_MAX_MODELS` (mặc định `2`): số model tối đa giữ đồng thời; khi SAM 2 bị đẩy khỏi cache, các embedding của nó cũng bị xoá.
- `MODEL_HUB_MAX_EMBEDDINGS` (mặc định `32`) & `MODEL_HUB_MAX_EMBEDDING_MB` (mặc định `256`): giới hạn LRU theo số lượng và dung lượng cho embedding cache; cũng tự giải phóng cùng `MODEL_HUB_IDLE_UNLOAD_SECONDS`.

### Cách dùng trên CVAT Web
Sau khi đăng ký model `interactor` (vd `atin_model_sam21_tiny_interactor`), nhấn F5 trên trình duyệt, mở **AI Tools (cây đũa thần) -> Prompting**:
- Lần bấm đầu trên một frame: CVAT gửi `frame_key` + điểm bấm tới `/interact`; khi Model Hub báo thiếu (`428 embedding_not_found`), CVAT mới gửi ảnh để encode và cache.
- Từ lần bấm thứ hai trên cùng frame (điểm dương, điểm âm, hoặc bounding box): CVAT chỉ gửi `frame_key` + prompts mới, **không gửi lại ảnh** và **không chạy lại image encoder**.

---

## 11. Tìm bằng chữ (YOLO-World v2)

Detector `framework: "yolo_world"` nhận 1 đến 10 cụm từ (mỗi cụm tối đa 64 ký tự, nên dùng tiếng Anh) qua trường form `text_prompts` (JSON list) của `/predict-file`, trả box có `label` là chính cụm từ đó.

- **Lý do chọn:** chạy bằng `ultralytics` đã có trong image. Grounding DINO cần thêm thư viện; YOLOE dùng MobileCLIP, có giấy phép riêng của Apple cho weight.
- **Giấy phép:** weight YOLO-World v2 và mã `ultralytics` là AGPL-3.0 (giống detector YOLO đang dùng); mã và weight CLIP ViT-B/32 là MIT.
- Ultralytics không công bố checksum của weight YOLO-World, nên script ghi hash lần tải đầu vào `<file>.sha256` và so sánh ở các lần sau.
- Bộ mã hoá chữ chạy trên CPU, không dùng VRAM. Loader không gọi `set_classes` của ultralytics vì hàm đó tự cài gói và tải CLIP.
