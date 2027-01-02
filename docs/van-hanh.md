# Hướng dẫn vận hành ATIN Label trên server dùng chung

Tài liệu này hướng dẫn cài đặt, cập nhật, quay lui, sao lưu, khôi phục và gỡ cài đặt **ATIN Label** trên máy chủ sản xuất dùng chung với CVAT cũ và các dịch vụ khác.

---

## 1. Tổng quan và nguyên tắc an toàn trên server dùng chung

ATIN Label được cấu hình để chạy **độc lập hoàn toàn** với CVAT hiện tại:

| Thành phần | CVAT hiện tại (giữ nguyên) | ATIN Label (app mới) |
| :-- | :-- | :-- |
| Compose project | `cvat` | `atinlabel` (`name: atinlabel`, không đặt `container_name`) |
| Thư mục cài đặt | `/mnt/atin/cvat` | `/mnt/atin/atinlabel` (thư mục riêng) |
| Thư mục dữ liệu | `/mnt/atin/docker-data/cvat` | `${ATINLABEL_DATA_DIR}` (ví dụ `/mnt/atin/atinlabel/data`) |
| Cổng trên host | `8080`, `8090` | Chỉ mở `8088` (`ATINLABEL_PORT`), `ai_engine` không mở cổng ra ngoài |
| Image Docker | `cvat/server`, `cvat/ui`, Nuclio | `atinlabel/server`, `atinlabel/ui`, `atinlabel/ai-engine` |
| Mạng Docker | `cvat_cvat` | `atinlabel_atinlabel` (đường dẫn khai báo trong `deploy/traefik-routes.yml`, không dùng nhãn container nên Traefik của CVAT cũ không thấy app này) |
| Cookie trình duyệt | `sessionid`, `csrftoken`, `sessionfresh` | `atinlabel_sessionid`, `atinlabel_csrftoken`, `atinlabel_sessionfresh` |

### 1.1 Giới hạn tài nguyên và xoay vòng log

Tất cả 11 service trong `docker-compose.yml` đều có `restart: unless-stopped`, giới hạn RAM/CPU (`mem_limit`, `cpus`) và xoay vòng log `json-file` để không làm cạn tài nguyên của dịch vụ khác:

| Service | `mem_limit` | `cpus` | Log rotation | Ghi chú |
| :-- | --: | --: | --: | :-- |
| `cvat_db` | `1g` | `1.0` | `20m × 5` | PostgreSQL 15 + healthcheck `pg_isready` |
| `cvat_redis_inmem` | `512m` | `0.5` | `20m × 5` | Redis 7 + healthcheck `redis-cli ping` |
| `cvat_redis_ondisk` | `1g` | `1.0` | `20m × 5` | Kvrocks 2.15 |
| `cvat_opa` | `256m` | `0.5` | `20m × 5` | Open Policy Agent |
| `cvat_server` | `2g` | `2.0` | `20m × 5` | Django + Uvicorn + Nginx nội bộ |
| `cvat_worker_main` | `2g` | `2.0` | `20m × 5` | Queue `import export notifications cleaning` |
| `cvat_worker_annotation` | `1536m` | `1.0` | `20m × 5` | Queue `annotation` (`NUMPROCS=1`) |
| `cvat_worker_chunks` | `2g` | `2.0` | `20m × 5` | Queue `chunks` |
| `cvat_ui` | `256m` | `0.5` | `20m × 5` | Nginx static UI |
| `traefik` | `256m` | `0.5` | `50m × 5` | Reverse proxy duy nhất ra cổng `${ATINLABEL_PORT:-8088}` |
| `ai_engine` | `6g` | `2.0` | `20m × 5` | `shm_size: 1g`, dùng GPU NVIDIA, chỉ mở nội bộ cổng `8081` |

### 1.2 Các điều kiện an toàn khiến script tự từ chối chạy

Cả `./deploy.sh` và `./backup.sh` đều chỉ làm việc trong chính thư mục chứa script và trên compose project `atinlabel`. Script sẽ **từ chối chạy ngay** trước khi sửa bất kỳ tệp hoặc container nào nếu phát hiện:

1. Biến môi trường `COMPOSE_PROJECT_NAME` trỏ tới project khác `atinlabel` hoặc `COMPOSE_FILE` trỏ tới file khác.
2. Đã tồn tại một compose project tên `atinlabel` thuộc thư mục khác.
3. Cổng `${ATINLABEL_PORT:-8088}` đang bị container khác (không phải `traefik` của chính deployment này) hoặc tiến trình khác trên host lắng nghe.
4. `ATINLABEL_DATA_DIR` (hoặc `--output-dir` của `backup.sh`) trỏ vào đường dẫn placeholder, thư mục gốc hệ thống (`/`, `/var`, `/mnt/atin`, `/mnt/atin/docker-data`, ...), chính thư mục mã nguồn hoặc thư mục cha của nó, có thành phần tên chứa `cvat`/`nuclio` bên ngoài repo, nằm trong thư mục chứa dấu hiệu ứng dụng khác (`docker-compose.yml`, `.git`, `manage.py`, ...), hoặc trùng/chồng lấn bind mount với container của dịch vụ khác.
5. Dung lượng đĩa trống dưới **30 GB** tại `ATINLABEL_DATA_DIR`, thư mục cài đặt, vùng lưu trữ Docker hoặc thư mục backup.
6. Thiếu Docker Engine, Docker Compose v2, GPU NVIDIA hoặc NVIDIA Container Toolkit runtime (đối với `./deploy.sh`).

### 1.3 Những thao tác TUYỆT ĐỐI CẤM trên server dùng chung

> [!CAUTION]
> Server đang chạy CVAT sản xuất và nhiều dịch vụ khác. Không bao giờ chạy các lệnh sau khi vận hành ATIN Label:
> - **Không** dùng `docker system prune`, `docker image prune`, `docker volume prune`, `docker builder prune` hoặc bất kỳ lệnh `prune` nào: có thể xóa nhầm dữ liệu, volume hoặc cache của dịch vụ khác.
> - **Không** dùng `docker compose down -v`: cờ `-v` xóa volume và có thể làm mất dữ liệu.
> - **Không** dùng `--remove-orphans` trên server dùng chung.
> - **Không** khởi động lại dịch vụ Docker daemon (`systemctl restart docker`, `service docker restart`): sẽ làm gián đoạn CVAT cũ và mọi container khác.
> - **Không** chạy `./deploy.sh` hay `./backup.sh` bằng `sudo`.
> - **Không** sửa, dừng hoặc nối vào mạng/container/volume của CVAT cũ (`cvat_*`).

---

## 2. Cài đặt lần đầu (Install)

### 2.1 Điều kiện tiên quyết

- Ubuntu/Linux có sẵn **Docker Engine**, **Docker Compose v2** (`docker compose`), **driver NVIDIA** và **NVIDIA Container Toolkit** (`nvidia` runtime trong Docker).
- Tài khoản Linux triển khai thuộc nhóm `docker` (kiểm tra bằng `id -nG` — không dùng `sudo`).
- Còn tối thiểu **30 GB** đĩa trống tại thư mục mã nguồn, thư mục dữ liệu `ATINLABEL_DATA_DIR` và vùng lưu trữ Docker (`/var/lib/docker`).
- Cổng **8088** (hoặc cổng chọn qua `ATINLABEL_PORT`) đang rảnh.

### 2.2 Kiểm tra trước khi cài (`--check`)

Di chuyển vào thư mục mã nguồn ATIN Label và chạy chế độ kiểm tra khô (`--check`). Lệnh này chỉ kiểm tra và in kế hoạch, **không** tạo `.env`, thư mục, image hay container:

```bash
cd /mnt/atin/atinlabel
ATINLABEL_HOST=<server-ip> \
ATINLABEL_PORT=8088 \
ATINLABEL_DATA_DIR=/mnt/atin/atinlabel/data \
./deploy.sh --check
```

Nếu không truyền `ATINLABEL_HOST`, script tự dò IP IPv4 chính của máy; nếu không truyền `ATINLABEL_DATA_DIR`, script dùng `${SCRIPT_DIR}/data`.

### 2.3 Cài đặt chính thức

```bash
cd /mnt/atin/atinlabel
ATINLABEL_HOST=<server-ip> \
ATINLABEL_PORT=8088 \
ATINLABEL_DATA_DIR=/mnt/atin/atinlabel/data \
./deploy.sh
```

Script thực hiện tuần tự:
1. Kiểm tra lại toàn bộ điều kiện an toàn (project, cổng, thư mục dữ liệu, ≥ 30 GB đĩa trống, GPU/runtime NVIDIA).
2. Nếu chưa có `.env`: tự tạo `.env` bằng `umask 077` với quyền **`600`**, sinh secret ngẫu nhiên 64 ký tự hex cho `DJANGO_SECRET_KEY`, `ATINLABEL_POSTGRES_PASSWORD`, `MODEL_HUB_API_KEY`, đặt `COMPOSE_PARALLEL_LIMIT=1`. **Không bao giờ in secret ra màn hình hoặc file log.**
3. Tạo cấu trúc thư mục dưới `${ATINLABEL_DATA_DIR}` và đánh dấu `.atinlabel-data`.
4. Kiểm tra hợp lệ cấu hình bằng `docker compose config -q`.
5. Build tuần tự từng image (`cvat_server`, `cvat_ui`, `ai_engine`) với `COMPOSE_PARALLEL_LIMIT=1`, `COMPOSE_BAKE=false`, bên trong container build riêng `atinlabel_builder` giới hạn 8 CPU và 8 GB RAM (đổi bằng `ATINLABEL_BUILD_CPUS`, `ATINLABEL_BUILD_MEMORY` trước khi tạo lần đầu), build xong thì dừng.
6. Khởi động 11 service (`docker compose up -d --no-build`) và chờ kiểm tra sức khỏe DB, server, UI, AI engine.

### 2.4 Tạo tài khoản quản trị (admin)

Nếu cơ sở dữ liệu chưa có tài khoản superuser, cuối quá trình cài đặt `./deploy.sh` sẽ hiển thị sẵn lệnh:

```bash
docker compose -p atinlabel exec cvat_server python3 ~/manage.py createsuperuser
```

### 2.5 Kiểm tra sau cài đặt

```bash
# 1. Trạng thái 11 container của project atinlabel
docker compose -p atinlabel ps

# 2. Kiểm tra API health của backend qua Traefik
curl -fsS -H "Host: <server-ip>" http://127.0.0.1:8088/api/server/health/?format=json

# 3. Kiểm tra AI engine nội bộ (ai_engine không mở cổng ra host)
docker compose -p atinlabel exec -T ai_engine \
  python -c "import urllib.request; print(urllib.request.urlopen('http://127.0.0.1:8081/health', timeout=5).read().decode())"

# 4. Mở trình duyệt tới http://<server-ip>:8088 và đăng nhập song song với CVAT cũ (:8080)
```

---

## 3. Cập nhật và quay lui (Update & Rollback)

### 3.1 Cập nhật phiên bản mới

1. Kéo mã nguồn mới về thư mục cài đặt:
   ```bash
   cd /mnt/atin/atinlabel
   git pull
   ```
2. Chạy kiểm tra trước khi cập nhật:
   ```bash
   ./deploy.sh --check
   ```
3. Chạy cập nhật:
   ```bash
   ./deploy.sh
   ```

Khi cập nhật, `./deploy.sh`:
- Giữ nguyên `.env` và toàn bộ secret hiện tại (siết lại quyền `600` nếu bị lệch).
- Gắn tag release mới dạng `rel-YYYYMMDD-HHMMSS-<git_sha>` và build tuần tự 3 image mới (`COMPOSE_PARALLEL_LIMIT=1`). Nếu build lỗi, `.env` và container đang chạy **không** bị thay đổi.
- Tự gọi `./backup.sh --label pre-deploy-<release> --keep 0` để sao lưu DB trước khi nâng cấp.
- Cập nhật `ATINLABEL_VERSION` trong `.env`, khởi động container mới, chờ healthcheck, đối chiếu bảng `django_migrations` để ghi `DB_CHANGED=true/false` vào `${ATINLABEL_DATA_DIR}/deploy/releases/<release>.env`.

### 3.2 Xem danh sách bản phát hành

```bash
./deploy.sh --list-releases
```

### 3.3 Quay lui phiên bản trước (`--rollback`)

1. Kiểm tra trước kế hoạch quay lui (không thay đổi hệ thống):
   ```bash
   ./deploy.sh --rollback --check
   # Hoặc chỉ định rõ một release cụ thể:
   ./deploy.sh --rollback rel-20261227-080000-abc1234 --check
   ```
2. Thực hiện quay lui:
   ```bash
   ./deploy.sh --rollback
   ```
   Thêm `--restore-db` nếu muốn **bắt buộc** khôi phục bản DB trước khi nâng cấp ngay cả khi migration không thay đổi:
   ```bash
   ./deploy.sh --rollback --restore-db
   ```

Cơ chế xử lý database khi quay lui:
- Nếu bản mới có thay đổi migration (`DB_CHANGED=true`), hoặc `django_migrations` hiện tại khác bản mục tiêu, hoặc truyền `--restore-db`: script sẽ **tự tạo một bản backup an toàn** (`pre-rollback-...`), dừng tạm các service backend (`cvat_server`, `cvat_worker_main`, `cvat_worker_annotation`, `cvat_worker_chunks`), khôi phục `database.sql.gz` từ bản backup mới nhất có cùng cấu trúc database với bản mục tiêu, rồi mới chuyển toàn bộ container về image cũ và chờ healthcheck.
- Nếu migration không thay đổi: giữ nguyên dữ liệu mới phát sinh và chỉ đưa các container về image cũ.

---

## 4. Sao lưu (Backup) và lịch chạy tự động (Cron)

### 4.1 Sao lưu thủ công và kiểm tra trước

```bash
cd /mnt/atin/atinlabel

# Kiểm tra điều kiện sao lưu, không ghi file
./backup.sh --check

# Sao lưu DB PostgreSQL + models.json + bảng kiểm kê SHA-256 của file weight
./backup.sh

# Sao lưu kèm đóng gói file weight (.pt/.onnx) vào models/weights.tar (bỏ qua .staging và .trash)
./backup.sh --include-weights

# Lưu ra thư mục khác và giữ tối đa 30 ngày
./backup.sh --output-dir /mnt/backups/atinlabel --keep 30
```

Mỗi lần chạy tạo một thư mục nguyên tử `${ATINLABEL_DATA_DIR}/backups/YYYYMMDD-HHMMSS[-label]/` (và cập nhật symlink `latest`) gồm:
- `database.sql.gz`: bản dump toàn bộ PostgreSQL của ATIN Label (`--clean --if-exists --no-owner --no-privileges`), đã kiểm tra `gzip -t`.
- `migrations.txt`: danh sách `django_migrations` tại thời điểm sao lưu.
- `models/models.json`: bản sao registry model của `ai_engine` (và các file `.json` registry khác nếu có).
- `models/weights_inventory.txt`: danh sách SHA-256, kích thước byte và đường dẫn tương đối của từng file weight.
- `models/weights.tar`: chỉ tạo khi truyền `--include-weights`.
- `metadata.txt` và `SHA256SUMS` (không chứa bất kỳ secret nào).

Chính sách dọn bản sao lưu cũ (`--keep DAYS`, mặc định `14`, truyền `--keep 0` để tắt): chỉ xóa các thư mục theo mẫu dấu thời gian quá `DAYS` ngày trong thư mục backup và **luôn giữ lại** bản backup mới nhất cùng các bản backup đang được hồ sơ release (`PRE_DEPLOY_BACKUP_DIR`) tham chiếu để phục vụ `--rollback`.

### 4.2 Sao lưu dữ liệu ảnh/video của task

Dữ liệu ảnh, video và chunk (`${ATINLABEL_DATA_DIR}/data`, `keys`) có dung lượng lớn nên cần đồng bộ riêng ra ổ/máy dự phòng bằng `rsync`:

```bash
rsync -aHAX --delete-delay /mnt/atin/atinlabel/data/data/ /mnt/backups/atinlabel-media/data/
rsync -aHAX /mnt/atin/atinlabel/data/keys/ /mnt/backups/atinlabel-media/keys/
```

### 4.3 Cấu hình Cron tự động

Mở crontab của tài khoản triển khai (`crontab -e`, không dùng `sudo`):

```cron
# Sao lưu DB và danh sách model ATIN Label mỗi ngày lúc 02:30 (có khóa flock chống chạy trùng)
30 2 * * * flock -n /tmp/atinlabel-backup.lock /mnt/atin/atinlabel/backup.sh --keep 14 >> /mnt/atin/atinlabel/data/logs/backup-cron.log 2>&1
```

### 4.4 Kiểm tra tính toàn vẹn bản sao lưu

```bash
cd /mnt/atin/atinlabel/data/backups/latest
sha256sum -c SHA256SUMS
gzip -t database.sql.gz
```

---

## 5. Khôi phục (Restore)

### 5.1 Khôi phục cơ sở dữ liệu PostgreSQL từ bản backup

Giả sử cần khôi phục từ `/mnt/atin/atinlabel/data/backups/latest` (hoặc một thư mục backup cụ thể):

```bash
cd /mnt/atin/atinlabel
BACKUP_DIR=/mnt/atin/atinlabel/data/backups/latest

# 1. Kiểm tra toàn vẹn bản backup trước khi đụng vào DB
(cd "$BACKUP_DIR" && sha256sum -c SHA256SUMS && gzip -t database.sql.gz)

# 2. Đảm bảo cvat_db đang chạy, dừng riêng các backend service của ATIN Label
docker compose -p atinlabel up -d --no-build cvat_db
docker compose -p atinlabel stop cvat_server cvat_worker_main cvat_worker_annotation cvat_worker_chunks

# 3. Ngắt kết nối đang mở tới DB của ATIN Label và nạp lại dữ liệu
docker compose -p atinlabel exec -T cvat_db sh -c \
  'PGPASSWORD="$POSTGRES_PASSWORD" psql -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d "$POSTGRES_DB" -c "SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname = current_database() AND pid <> pg_backend_pid();"'

# Bắt đầu từ schema trống, vì bảng do bản mới thêm vào không có trong backup và sẽ chặn lệnh xoá.
# "-1" chạy trong một transaction: nếu lỗi thì database giữ nguyên như trước.
{ echo 'DROP SCHEMA public CASCADE; CREATE SCHEMA public;'; gzip -dc "$BACKUP_DIR/database.sql.gz"; } | docker compose -p atinlabel exec -T cvat_db sh -c \
  'PGPASSWORD="$POSTGRES_PASSWORD" psql -q -1 -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d "$POSTGRES_DB"'

# 4. Khởi động lại toàn bộ stack ATIN Label và kiểm tra sức khỏe
docker compose -p atinlabel up -d --no-build
docker compose -p atinlabel ps
```

### 5.2 Khôi phục registry model và file weight

```bash
DATA_DIR=/mnt/atin/atinlabel/data
BACKUP_DIR=/mnt/atin/atinlabel/data/backups/latest

# Khôi phục models.json
cp -p "$BACKUP_DIR/models/models.json" "$DATA_DIR/ai_engine/registry/models.json"

# Nếu bản backup có models/weights.tar (--include-weights):
tar -C "$DATA_DIR/ai_engine/models" -xf "$BACKUP_DIR/models/weights.tar"

# Đối chiếu checksum các file weight theo weights_inventory.txt:
(cd "$DATA_DIR/ai_engine/models" && cut -f1,3 "$BACKUP_DIR/models/weights_inventory.txt" | awk -F'\t' '{print $1 "  " $2}' | sha256sum -c -)

# Khởi động lại riêng ai_engine để nạp registry mới
docker compose -p atinlabel restart ai_engine
```

### 5.3 Khôi phục sang máy chủ mới

1. Cài đặt Docker, NVIDIA driver/runtime, sao chép repo tới `/mnt/atin/atinlabel`.
2. Nếu giữ `.env` cũ, sao chép `.env` sang máy mới với quyền `chmod 600 .env`; đồng bộ trước `data/`, `keys/`, `ai_engine/models/` vào `${ATINLABEL_DATA_DIR}`.
3. Chạy `./deploy.sh --check` rồi `./deploy.sh`.
4. Nếu nạp DB từ bản dump trên máy cũ, thực hiện bước **5.1** rồi `docker compose -p atinlabel up -d --no-build`.

---

## 6. Gỡ cài đặt an toàn (Uninstall)

Quy trình sau **chỉ** dừng và gỡ các thành phần của ATIN Label, tuyệt đối không làm ảnh hưởng tới CVAT cũ hay các container khác trên server:

1. Dừng và gỡ container cùng mạng riêng `atinlabel_atinlabel` (**không** thêm `-v` hay `--remove-orphans`):
   ```bash
   cd /mnt/atin/atinlabel
   docker compose -p atinlabel down
   ```
2. Gỡ riêng các image do ATIN Label tạo (kiểm tra danh sách trước, sau đó xóa đúng tên image `atinlabel/*`):
   ```bash
   docker images --format '{{.Repository}}:{{.Tag}}' | grep '^atinlabel/'
   # Xóa đích danh từng tag không còn dùng, ví dụ:
   docker image rm atinlabel/server:<tag> atinlabel/ui:<tag> atinlabel/ai-engine:<tag>
   ```
   Gỡ container build: `docker buildx rm atinlabel_builder`.
3. Xóa dòng cron sao lưu của ATIN Label trong `crontab -e`.
4. Nếu chắc chắn không cần giữ lại dữ liệu (nên chuyển bản backup cuối ra ngoài trước), mới xóa thư mục dữ liệu `${ATINLABEL_DATA_DIR}` và thư mục mã nguồn `/mnt/atin/atinlabel`.
5. Xác minh lại CVAT cũ và các dịch vụ khác vẫn chạy bình thường:
   ```bash
   docker ps
   ```

---

## 7. Xử lý sự cố thường gặp

| Triệu chứng | Nguyên nhân & Cách xử lý |
| :-- | :-- |
| `Cannot connect to Docker daemon` | User chưa thuộc nhóm `docker` hoặc Docker chưa chạy. Thêm user vào nhóm `docker` và đăng nhập lại phiên shell; **không** chạy script bằng `sudo`. |
| `Port 8088 is already used...` | Có container hoặc dịch vụ khác đang giữ cổng `8088`. Kiểm tra bằng `ss -ltnp \| grep 8088` hoặc `docker ps`; đổi `ATINLABEL_PORT` sang cổng rảnh (ví dụ `8089`). |
| `ATINLABEL_DATA_DIR ... forbidden` / `overlaps` | Đường dẫn dữ liệu trỏ nhầm vào thư mục CVAT cũ, ứng dụng khác hoặc bind mount đang dùng. Đặt `ATINLABEL_DATA_DIR` sang thư mục riêng (ví dụ `/mnt/atin/atinlabel/data`). |
| `Insufficient free disk space ... minimum 30.0 GB` | Phân vùng chứa code, dữ liệu hoặc Docker còn dưới 30 GB trống. Giải phóng dung lượng an toàn hoặc chuyển `ATINLABEL_DATA_DIR` sang phân vùng rộng hơn. |
| `NVIDIA Container Toolkit runtime ('nvidia') is not configured` | Server thiếu `nvidia-container-toolkit` hoặc chưa cấu hình `nvidia` runtime cho Docker. Cài và cấu hình toolkit ở mức hệ thống trước khi chạy `deploy.sh`. |
| GPU hết VRAM khi chạy cùng CVAT cũ | Giảm `MODEL_HUB_VRAM_FRACTION` (ví dụ `0.3`), `MODEL_HUB_MAX_MODELS=1` hoặc rút ngắn `MODEL_HUB_IDLE_UNLOAD_SECONDS` trong `.env`, sau đó chạy `docker compose -p atinlabel up -d --no-build ai_engine`. |
| `Health check timed out` | Kiểm tra log cụ thể của service lỗi: `docker compose -p atinlabel ps` và `docker compose -p atinlabel logs --tail=100 cvat_server ai_engine`. Nếu mới nâng cấp, quay lui bằng `./deploy.sh --rollback`. |
