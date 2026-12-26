# Nhật ký làm việc

Do Claude ghi. Mục mới nằm ở cuối. Mỗi mục: việc đã làm, lỗi gặp phải, cách xử lý.
Quyết định quan trọng nằm ở [decisions.md](decisions.md). Kế hoạch: [docs/README.md](../docs/README.md).

## Trạng thái

| Phase | Nội dung | Trạng thái |
| :-- | :-- | :-- |
| 0 | Nền tảng | Đang làm |
| 1 | Tách app, tinh gọn | Chưa |
| 2 | Autolabel nhanh, an toàn | Chưa |
| 3 | Quản lý model trên web | Chưa |
| 4 | Giao diện, thống kê | Chưa |
| 5 | Editor, re-autolabel | Chưa |
| 6 | Chuyển dữ liệu, phát hành | Chưa |
| 7 | AI nâng cao (SAM 2, tìm bằng chữ, chạy hàng loạt) | Chưa |

## 2026-12-27: Phase 0

**Đã làm**
- Xoá `quan/` (808 MB, bản sao của repo) sau khi so SHA-256 từng file: không có gì riêng.
- Tạo git, commit gốc 3.332 file, tag `baseline`. Không có secret, weight, `nuctl`.
- Viết `dev/agy/run.py` (chạy agy, chờ quota) và `dev/agy/guard.py` (chặn agy ra ngoài thư mục). Test bộ gác: 29/29 đạt.
- Task thử `P0-pilot`: 6/6 thao tác được cho phép hoặc chặn đúng, mất 2 phút.
- Xem server ở chế độ chỉ đọc, không thay đổi gì.
- Bật Docker Desktop, bắt đầu build image `atinlabel/server:dev`.
- Giao agy task `P0-5-model-hub`.

**Lỗi và cách xử lý**

| Lỗi | Nguyên nhân | Xử lý |
| :-- | :-- | :-- |
| Commit gốc đầu tiên chỉ có 1 file | `git add` lỗi ở symlink Linux `helm-chart/analytics`; Claude đã ẩn thông báo lỗi nên không thấy ngay | Bỏ qua symlink trong `.git/info/exclude`, commit lại, chuyển tag `baseline` sang commit đúng |
| Bộ gác để lọt `git -C . push` | Mẫu kiểm tra không tính tham số của `-C` | Sửa mẫu, thêm test |
| Không bật được Docker Desktop | Cài trong `AppData\Local\Programs`, không ở `Program Files` | Tìm lại đường dẫn từ registry |
| Lệnh PowerShell của agy in "Access is denied" cho `profile.ps1` | Profile nằm trong OneDrive, agy không đọc được | Vô hại, lệnh vẫn chạy; không sửa máy của bạn |

**Lưu ý**
- Docker trên máy này có sẵn 7 volume `cvat_*` từ trước. Không đụng tới.
- Kiểm tra model-hub trước khi sửa: 64 đạt, 2 lỗi, 1 bỏ qua.
- **P0-5 model-hub: xong.** agy làm 8,3 phút, đạt QC ngay vòng đầu. Preload model lạ chỉ cảnh báo một dòng, `/health` thành công không còn ghi log, test không phụ thuộc registry thật nữa. Claude chạy lại toàn bộ test: không còn lỗi.
- **P0-3 môi trường dev: xong phần cấu hình** (agy 11,3 phút, đạt vòng đầu). `docker-compose.dev-local.yml` hợp lệ, chưa chạy thật vì image server còn đang build.
- Chuyển sang chạy song song nhiều phiên agy trong worktree riêng: P1-2, P2-3, sau đó thêm P1-1, P0-4. Giới hạn bởi RAM máy (còn trống khoảng 2,5 GB khi đang build Docker).
- **Lỗi: P1-1 báo thành công nhưng không làm gì** (0,6 phút, trả lời rỗng). agy đọc file `.git`, lớp quyền riêng của agy tự từ chối và kết thúc phiên. Xử lý: bộ gác chặn sớm để agy nhận lỗi rồi làm tiếp; bộ chạy coi trả lời rỗng là chưa xong và chạy lại cùng phiên. Không bật `--dangerously-skip-permissions`.
