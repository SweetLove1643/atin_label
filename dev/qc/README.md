# Script kiểm tra thật (QC)

Claude dùng để thử app bằng trình duyệt và API, ngoài các test tự động. **Chỉ chạy trên dữ liệu tên QC.** Tài khoản đọc từ `dev/agy/state/server-qc.sh` và `server-qc-user.sh` (không đưa vào git). Chạy từ một thư mục tạm với `PYTHONUTF8=1`; vài script cần file mẫu (model `.pt`, ảnh, zip) nằm cạnh nó. Số id task/project ghi trong script là của lần chạy 2026-12-27, sửa lại trước khi dùng.

| Script | Việc |
| :-- | :-- |
| `e2e.py`, `snap.py` | Upload model → autolabel; điểm tin cậy, hoàn tác, backup |
| `bad.py` | Tắt AI engine giữa chừng. **Không chạy trên server nữa**: đã có người dùng thật |
| `ses.py` + `m1`, `m3`–`m6`, `pre2`, `imp` | Trang Models, preset, Import trên trình duyệt (cần Playwright và Chrome); `BASE` chọn địa chỉ app |
| `old-cvat.compose.yml`, `seed_old.py`, `back.py` | CVAT gốc (tag `baseline`, cổng 8089) làm nguồn; tạo mẫu; so hai chiều. Cần thư mục `../oldpk` có `clickhouse-connect==1.3.0 lz4==4.4.4 zstandard==0.23.0` |
| `k2.py`, `k8.py`, `ch.py` | Export/import, 3 người cùng lúc, tốc độ tải ảnh |
| `editor_repeat.py`, `dark.py` | Mở editor lặp lại; tìm chữ khó đọc ở chế độ tối |
| `up.sh <thư mục code> [thư mục UI]` | Chạy app dev ở cổng 8088 |
| `update-server.sh` | Đẩy commit hiện tại lên server (nhánh `develop` ở đó) và chạy `deploy.sh`. App gián đoạn ngắn: kiểm tra không ai đang dùng |
| `wait_agy.sh <pid…>` | Chờ một phiên agy kết thúc |
| `labels`, `users_api`, `users_page`, `pages`, `suggest` | Bản v1.2.0: bảng label, quyền và trang Users, mọi trang, gợi ý nhãn (`BOXES=1` dùng 4 box cố định thay model) |
| `k1`, `k8b`, `re2`, `st`, `ed`, `ai`, `sam`, `bat3`, `k12`, `ui1` | Bản v1.1.0: vẽ/lưu, 3 tài khoản, re-autolabel, thống kê, canvas và lưu lỗi, SAM và tìm chữ, batch và hoàn tác, chuyển ảnh, mọi trang |
| `reauto`, `zoom`, `fps`, `soak`, `gpu`, `firstload` | Bản v1.3.0: re-autolabel nhiều ảnh, nhớ zoom, FPS khi có nhiều box, dùng liên tục (`MIN` phút), tải GPU cạnh app khác (`OTHER`), dung lượng tải trang đầu |
