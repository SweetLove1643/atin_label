# Nhật ký làm việc

Do Claude ghi. Mục mới nằm ở cuối. Mỗi mục: việc đã làm, lỗi gặp phải, cách xử lý.
Quyết định quan trọng nằm ở [decisions.md](decisions.md). Kế hoạch: [docs/README.md](../docs/README.md).

## Trạng thái

| Phase | Nội dung | Trạng thái |
| :-- | :-- | :-- |
| 0 | Nền tảng | **Xong** |
| 1 | Tách app, tinh gọn | **Xong** |
| 2 | Autolabel nhanh, an toàn | **Xong** |
| 3 | Quản lý model trên web | **Xong** |
| 4 | Giao diện, thống kê | **Xong** |
| 5 | Editor, re-autolabel | **Xong**, trừ vài mục nhỏ |
| 6 | Chuyển dữ liệu, phát hành | **Xong**, còn K10–K12 |
| 7 | AI nâng cao | **Xong** |

Việc còn lại và số đo: [docs/10-tinh-trang-va-viec-con-lai.md](../docs/10-tinh-trang-va-viec-con-lai.md).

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
- **P0-4 script đo: xong** (agy, đạt vòng đầu). Môi trường dev chạy thật được: API trả 200, 9 service dùng khoảng 1 GB RAM.
- **Đo code gốc** ([baseline.md](../docs/reports/baseline.md)): autolabel tốn 161 ms/ảnh và 313 ms/frame video **chỉ để đọc ảnh**; dùng lại chunk và bỏ PNG còn khoảng 1 ms và 20 ms. Nén gzip làm tải chunk chậm hơn 2,4 lần mà chỉ giảm 1% dung lượng.
- **P1-2 gỡ module backend: xong** (agy 19,6 phút, đạt vòng đầu). Bớt khoảng 84.500 dòng: webhooks, consensus, quality control, analytics, growth. Test đạt, 28.048 test phân quyền đạt, cài sạch trên database trống.
- **P2-3 AI engine: xong sau 2 vòng.** Tự nhả model khi rảnh, giới hạn VRAM, bắt buộc API key, nhiều request cùng lúc không làm hỏng model đang dùng.
- **P1-1 cookie và thương hiệu: xong sau 2 lượt chạy.** Ba cookie đổi tên nên không đụng CVAT cũ khi dùng chung địa chỉ IP.

| Lỗi | Nguyên nhân | Xử lý |
| :-- | :-- | :-- |
| P2-3: engine **không khởi động được**, trong khi agy báo test đạt | agy xoá nhầm một `import`; test liên quan bị bỏ qua vì máy không có FastAPI | Tạo image test `atinlabel/engine:test`, trả lại agy sửa. Quy định mới: test bị bỏ qua xem như chưa chạy |
| P2-3: VRAM tăng vọt khi đổi model | Nạp model mới trước khi nhả model cũ | Nhả trước, nạp sau; có test đếm số model mở |
| Test backend lỗi hàng loạt ở lần chạy đầu | Bộ chạy test thiếu Redis và OPA, không phải lỗi code | Mỗi container test có Redis và OPA riêng |
| P1-1: 2 test mới bị lỗi | Test viết sai, code đúng | Claude sửa hai dòng test |

- **P1-4 compose và dọn repo: xong** (agy 11,6 phút). Chỉ mở cổng 8088, mọi dữ liệu nằm dưới `ATINLABEL_DATA_DIR`. Claude đổi `ipc: host` thành bộ nhớ riêng để tách khỏi hệ thống server. Phát hiện danh sách model sẽ mất khi cập nhật container; đã đưa vào task P2-4.
- **04:12 hết quota nhóm Claude trong agy.** P2-1 và P3-1 tự chuyển sang Gemini, giữ nguyên phần đang làm. Hai task này dùng hết 5 giờ và **50% quota tuần** của nhóm đó.
- **04:20 Gemini còn 4%**, reset lúc 04:28. Bộ chạy tự chờ và chạy tiếp.
- **04:30–04:40 máy thiếu RAM, cả 3 phiên agy bị dừng.** Docker chiếm 7,4 GB: build giao diện 2 GB, môi trường dev 1,1 GB, phần lớn còn lại là bộ nhớ đệm file. Xử lý: tắt môi trường dev khi không dùng (dữ liệu giữ nguyên), trả bộ nhớ đệm về Windows (RAM trống từ 1,9 lên 5,2 GB), mỗi lúc chỉ chạy một việc nặng. Không mất code: hai tiến trình agy còn sống được nối lại, phiên thứ ba chạy tiếp từ chỗ dở.
- **P3-1 API quản lý model: xong.** Upload theo luồng, kiểm tra file trong tiến trình riêng, đăng ký, sửa, xoá vào thùng rác, giữ 3 phiên bản. 97 test đạt trong container.

| Lỗi | Nguyên nhân | Xử lý |
| :-- | :-- | :-- |
| Thêm model sẽ **luôn thất bại trên server** dù mọi test đạt | Giới hạn 2 GB tính trên bộ nhớ ảo; PyTorch bản CUDA cần 13 GB ảo, dù chỉ dùng 0,44 GB RAM (đo trên server) | Theo dõi RAM thật, vượt mức thì dừng tiến trình; thời gian chờ từ 30 lên 120 giây |
| Tiến trình đọc file model lạ nhận được API key | Thừa hưởng biến môi trường | Bỏ mọi biến chứa KEY, TOKEN, SECRET, PASSWORD; có test |

- **Thao tác trên server 04:50:** chạy một lệnh Python ngắn trong container `cvat_model_hub` để đo bộ nhớ, không dùng GPU. Tác dụng phụ: thư viện Ultralytics tự tạo file cài đặt `/root/.config/Ultralytics/settings.json` bên trong container đó. Không ảnh hưởng dịch vụ.
- **P2-1 bảo vệ nhãn khi autolabel: xong.** Trước khi xoá nhãn cũ, chạy thử frame đầu rồi ghi bản sao lưu (giữ 5 bản mỗi task/job); lỗi tạm thời thử lại 2 lần, hỏng 10 frame liên tiếp thì dừng; tiến độ theo job chạy đúng 0–100%; ngưỡng 0 được giữ. Tôi chạy lại: lambda_manager 85 test, không lỗi (5 test bỏ qua có sẵn từ code gốc), test_rq 8, events 29, migrations sạch.
- agy báo 7/28048 test luật OPA lỗi do quá 5 giây mỗi test. Task này không sửa file luật nào, nên nhiều khả năng do máy tải nặng; **chưa xác nhận**, sẽ chạy lại toàn bộ khi máy rảnh.
- Nút hoàn tác trên giao diện chưa có, thuộc phase 5 (docs/06, mục 6.3). Hiện chỉ khôi phục được bằng code phía server.
- **P1-3 gỡ giao diện thừa: xong, phase 1 hoàn tất.** Bỏ khoảng 15.400 dòng giao diện: webhook, consensus, quality control, analytics, lời mời GitHub star, email quảng cáo. Giữ issue của reviewer, Ground Truth, replica. Type check, lint, build đều đạt trong container (`bash dev/test_ui.sh`). Chưa mở thử bằng trình duyệt.

| Lỗi | Nguyên nhân | Xử lý |
| :-- | :-- | :-- |
| Build giao diện luôn thất bại | Thiếu file `decoder.onnx` của plugin SAM; file này không có trong mã nguồn gốc | Cho phép build khi thiếu. **Plugin SAM kiểu cũ sẽ không chạy được** cho tới khi có SAM 2 ở phase 7 |
| Lint hỏng 1 lỗi | Dòng quá dài từ P1-1 | Tách dòng |
| Script build của tôi báo lint hỏng 2 lần | Chép thiếu file cấu hình ESLint | Sửa `dev/test_ui.sh` |
- **P2-2 đọc frame nhanh: xong.** Đo trên máy dev, giá trị giữa của 40 frame, cùng lúc có việc khác chạy nên chỉ lấy để so sánh tương đối: video 421 → 28 ms/frame, ảnh rời 62 → 2,6 ms/frame. Mỗi lúc gửi 3 frame tới model (`CVAT_AUTOLABEL_CONCURRENCY`), kết quả vẫn ghi đúng thứ tự. 96 test, không lỗi (5 test bỏ qua có sẵn).
- **Chưa kiểm chứng:** frame video nay gửi dạng JPEG 95 thay vì PNG. Phải so số khung và độ khớp trên model thật (GPU server) trước khi phát hành; nếu lệch quá 1% thì quay lại PNG.
- 05:25 quota Gemini 5 giờ còn 13%, reset 09:28. Runner tự chờ; trong lúc đó chạy các bộ test lớn.
- **05:43 test lớn trên code đã gộp:** toàn bộ luật phân quyền đạt 28048/28048; các lỗi quá 5 giây trước đó là do máy bận. Bốn nhóm test backend lỗi vì container test không cho ghi file tạm vào `/opt/cvat` (lỗi môi trường); đã sửa image và đang chạy lại.
- 05:33 quota Gemini 5 giờ hết. Ba phiên agy đang chờ, tự chạy tiếp lúc khoảng 09:10–09:28.
- **05:50 toàn bộ test backend đạt** sau khi sửa môi trường test: engine (gồm 3D), dataset_manager, iam, organizations, access_tokens, events. 53 mục bị bỏ qua trong test định dạng dữ liệu là các định dạng do chính test gốc đánh dấu không áp dụng.
- Đang build image app thật từ code đã gộp để thử bằng trình duyệt trong lúc chờ quota.
- **05:54 thiếu RAM lần hai** khi build image: Docker giữ khoảng 5 GB bộ nhớ đệm file, ba việc nền bị dừng (hai phiên agy đang ngủ chờ quota, và lệnh build). Không mất code. Xử lý: xả bộ nhớ đệm mỗi 20 giây trong lúc build (`dev/agy/wait-build.sh`), rồi nối lại hai phiên agy.
- **06:05 thử app thật bằng Chrome ẩn** (`dev/smoke/smoke.py`): 15 trang gồm đăng nhập, danh sách, 4 task và 4 editor đều mở được, không có exception. Cookie có tên riêng `atinlabel_*`.

| Phát hiện | Nguyên nhân | Xử lý |
| :-- | :-- | :-- |
| Mở trang nào cũng mất hơn 5 giây khi AI engine tắt | App chờ kiểm tra AI engine (4,0 giây) rồi mới tải dữ liệu trang; có từ code gốc | Đưa vào P4-2: tải trang không chờ engine |
| Lỗi 404 ở mọi trang | Gọi API `user-agreements` không tồn tại ở backend | Bỏ, trong P4-2 |
| App tải font từ Google | Mặc định của code gốc | Đóng gói font vào app, trong P4-2 |
- **P4-1 API thống kê: xong (10:12).** Thống kê project, task, job; danh sách có số gộp trong một truy vấn. 12 test đạt trên cả SQLite và PostgreSQL, 164 test API project/task/job đạt.
- **P2-4 gọi thẳng AI engine, bỏ Nuclio: xong (10:20).** lambda_manager và thống kê 115 test (5 test bỏ qua có sẵn), engine 95 test, type check và lint đạt. Danh sách model nằm ở ổ dữ liệu, không mất khi thay container. **Chưa thử với model thật**, sẽ làm khi đo trên server.

| Lỗi | Nguyên nhân | Xử lý |
| :-- | :-- | :-- |
| SQL riêng cho PostgreSQL chưa từng được test | Bộ test chạy SQLite | Thêm `python dev/test_backend.py --postgres` |
| Thống kê task 100.000 box mất ~4 giây (mục tiêu 2) | Biểu thức cắt chuỗi toạ độ lặp lại nhiều lần cho mỗi box | Dùng `SPLIT_PART`; còn 1,5–1,9 giây, số đếm không đổi |
| Engine tắt thì mọi trang báo lỗi (bản của agy) | Lỗi 503 không còn được bỏ qua | Coi như chưa có model; chờ kết nối tối đa 2 giây |
| RAM trống còn 1,1 GB | Nhiều phiên cùng chạy test | Tối đa 3 container test backend trên cả máy |
| Hai phiên giành cùng container kiểm tra giao diện | Kiểm tra tên rồi mới tạo | Tạo container chính là giành khoá |
| Một test engine lỗi 1 lần rồi đạt 7 lần sau | Chưa rõ; không lưu được tên test lần lỗi | **Chưa giải quyết.** Từ nay lưu toàn bộ kết quả để bắt lại |

- 10:05 nhóm Claude/GPT trong agy hết quota **tuần**, reset 02/01–03/01/2027. Từ giờ chỉ còn Gemini.
- **P5-1 tải ảnh nhanh: xong (11:05).** Không gzip ảnh/zip; task mới dùng chunk tĩnh; tải trước theo hướng đi, huỷ khi nhảy xa. Đo bằng Chrome (`dev/smoke/frames.py`), task T4, đi qua 200 frame, mạng giả lập 100 Mbit/s: bản cũ khựng 5 lần (7,6 giây), bản mới 0 lần. Trên localhost với cache server đã ấm: 1–2 lần (dưới 0,5 giây) so với 0. Tốc độ mỗi bước không đổi. Nhảy ngẫu nhiên 50 lần không sai frame, không treo. Bộ nhớ trình duyệt 2,9 GB so với 2,7 GB, không tăng dần.
- **P2-5 tiến độ autolabel: xong (11:12).** Hiện số frame xong, tốc độ, số frame lỗi; hỏi trạng thái mỗi 2 giây, mất mạng thì giãn dần. 112 test (5 bỏ qua có sẵn), type check và lint đạt. Chưa xem bằng mắt trên app chạy model thật.

| Lỗi | Nguyên nhân | Xử lý |
| :-- | :-- | :-- |
| Canvas có thể không hiện ảnh khi công cụ khác cùng xin frame đó (bản của agy) | Yêu cầu mới từ chối cả frame đã có sẵn | Trả frame có sẵn trước khi xét yêu cầu mới |
| Có thể mất frame video khi giải mã (bản của agy) | Dựa vào thứ tự ảnh hoàn thành | Đếm số ảnh thay vì dựa thứ tự |
| Tab Chrome sập một lần khi đo | Khả năng cao do máy thiếu RAM; chạy lại 240 lượt nhảy không sập | Theo dõi tiếp |

- 10:37 quota Gemini 5 giờ hết, reset 14:28. P3-2 và P4-2 tự chạy tiếp.
- **11:20 đo trên GPU server, JPEG so với PNG:** 120 ảnh 1080p cắt từ 2 ảnh mẫu của Ultralytics, model `crowd_detection_model_yolo26_person_detection`, ngưỡng 0,35. JPEG 95 cho 91 khung, PNG 95 khung (lệch 4,2%, giới hạn 1%); IoU trung bình 0,984. **Không đạt, bỏ JPEG.** Suy luận khoảng 25 ms mỗi ảnh.
- **Đổi sang BMP cho frame video:** không mất dữ liệu (test so từng điểm ảnh với PNG). Mã hoá + giải mã một ảnh 1080p: BMP 12 ms, JPEG 25 ms, PNG 132 ms; mỗi frame khoảng 6 MB trong mạng Docker nội bộ. lambda_manager 112 test, 3D 12 test, dữ liệu task 19 test đều đạt.
- **Thao tác trên server:** chạy một container tạm `atinlabel_accuracy` (tự xoá, không mạng, 2 CPU, 3 GB RAM, đỉnh VRAM 194 MB), chỉ đọc file model và image `cvat-model-hub:latest` có sẵn. Danh sách container, giờ khởi động và số lần khởi động lại của mọi dịch vụ khác giống hệt trước và sau; VRAM về lại 5.498 MiB.
- **11:30 chạy lại toàn bộ test backend trên code đã gộp:** 9/10 nhóm đạt ngay. Một nhóm có 11 lỗi ở phần chuyển dữ liệu task sang cloud storage (`movetasktobackingcs`): từ P5-1 task mới dùng chunk tĩnh, mà code gốc chỉ cho chuyển task không dùng chunk tĩnh. Sửa điều kiện trong test, chạy lại nhóm đó đạt. **Giới hạn cần biết:** muốn dùng tính năng này thì đặt `CVAT_ALLOW_STATIC_CACHE=no` trước khi tạo task; mặc định app không dùng nó.
- **14:34 máy thiếu RAM, tiến trình theo dõi agy bị dừng:** P3-2 và P4-2 vừa chạy tiếp lúc 14:29 (quota Gemini 25%) thì Claude Code dừng hai script theo dõi. Hai agy bên trong vẫn sống, code không mất. Không khởi động lại để tránh hai agy cùng sửa một thư mục; gắn lại bằng `dev/agy/adopt.py`. RAM trống lúc đó 2,7/15,8 GB nên chưa mở thêm session agy.
- **15:00–15:40 P4-2 giao diện chung (xong):** thanh bên trái, breadcrumb, sáng/tối, trang "My work". Mở trang Tasks khi AI engine tắt: 5,4 s → 1,7–1,9 s. Lỗi tôi tìm ra khi mở bằng trình duyệt thật và đã sửa:
  - Cả app sập trước khi biết phiên bản server (kiểm tra kiểu và build không thấy).
  - Link đặt lại mật khẩu bị đẩy về trang đăng nhập.
  - Icon đen trên nền đen ở chế độ tối (52 icon).
  - Lượt mở editor quá 20 s: không phải lỗi app. Mở 48 lần không treo, chậm theo RAM trống của máy (2–7 s khi còn trên 2,9 GB, 5–15 s khi còn khoảng 1,5 GB).
- **15:20–15:40 P3-2 API quản lý model và preset (xong):** 119 test đạt, preset và hub chạy cả trên PostgreSQL. Thử với engine thật (không GPU) thấy lỗi mọi upload từ trình duyệt bị từ chối 415; đã sửa và thêm test đăng nhập kiểu trình duyệt. Upload 200 MB: server chỉ thêm khoảng 70 MB RAM. Chưa thử đăng ký và chạy một model thật.
- **15:21–15:30 P6-2 script triển khai (xong, chưa chạy trên server):** đọc toàn bộ script. Sửa: khôi phục database khi rollback bị hỏng nếu bản mới có thêm bảng (đã chứng minh và thử lại trên PostgreSQL thật), chọn nhầm backup khi lùi nhiều bản, đường dẫn dữ liệu trong hướng dẫn nằm ngoài thư mục được phép.
- **15:45–17:40 Cài lên server, cổng 8088 (chạy được):**
  - Lần đầu thất bại: `redis_ondisk` khởi động lại liên tục, vì thư mục gắn vào che mất file cấu hình trong image và thiếu quyền ghi. Đã có `deploy/kvrocks.conf` riêng; `deploy.sh` nay nêu tên dịch vụ lỗi kèm log.
  - Trước khi cài đã bỏ nhãn Traefik (Traefik của CVAT cũ đọc được nhãn của mọi container) và giới hạn tài nguyên khi build.
  - Các container khác trên server: danh sách, image và ID giống hệt trước khi cài.
  - Model thật trên GPU: tải lên, kiểm tra, đăng ký, autolabel đều được. 40 ảnh trong 3,3 s; 400 ảnh trong 30,3 s. Toạ độ box trùng khớp với chạy trực tiếp bằng Ultralytics.
  - K3 đạt (engine tắt: báo 503, đủ 5/5 nhãn). K4 đạt phần báo lỗi và giữ nhãn đã lưu; phần hoàn tác chờ P5-3. K9 đạt với thao tác ghi (403); lượt đọc gặp lúc engine đang bật lại, cần thử lại.
  - Để lại trên app mới: tài khoản `atinlabel_qc` (admin) và `atinlabel_qc_user`, 2 task và 1 model tên QC. Sẽ dọn khi nghiệm thu xong.
- **16:04 Hết quota tuần Gemini** (cấp lại 21:55). P5-3 và P3-3 dừng giữa chừng, code còn nguyên trong worktree. Cùng lúc Claude Code dừng các lệnh nền vì máy thiếu RAM.
- **17:40–17:55 Trong lúc chờ quota:** đọc hết code dở của P5-3 (thiết kế đạt, 120 test cũ đạt, còn thiếu test mới) và chạy lint cho P3-3 (17 lỗi). Đã ghi hướng dẫn vào `dev/agy/state/feedback.md` trong từng worktree. Tới 21:58 chạy lại cả hai với `--feedback dev/agy/state/feedback.md`.
- **21:58–22:35 (quota cấp lại, chạy tiếp):**
  - Bốn phiên agy cùng lúc làm máy thiếu RAM; Claude Code dừng bộ chạy, các phiên agy treo hoặc thoát sớm. Chạy lại tối đa 2–3 phiên, không mất code.
  - **P3-3 trang Models (xong):** thử bằng trình duyệt với GPU thật: thêm, chạy thử trên ảnh, nạp/nhả, bật/tắt, thay weight, quay lại bản cũ, xoá (phải gõ tên). User thường không có nút quản lý. Đã sửa: file có tên tiếng Việt sẽ không tải lên được. Chưa thử preset theo dự án trên trình duyệt.
  - **P5-3 điểm tin cậy và hoàn tác (xong):** 128 test đạt; trên PostgreSQL 7/8, test còn lại hỏng do cách Django bọc test trong giao dịch, đã kiểm chứng phần đó bằng backup thật trên server. Hoàn tác trả lại đúng nhãn cũ.
  - Cập nhật server bằng `deploy.sh`: dưới 5 phút, có backup trước, dịch vụ khác không đổi.
  - **Team đã bắt đầu dùng app** (project `atin_project`, task `tsh_crowd_detection`). Dữ liệu còn nguyên sau khi cập nhật.
- **22:40–23:15 P6-1 chuyển dữ liệu từ CVAT (xong):**
  - Dựng một CVAT gốc riêng trên máy dev làm nguồn, chuyển sang server: 1 project (ảnh, video, box, polygon, mask, skeleton, tag, thuộc tính, track, job nhân bản kiểu cũ) và 1 task lẻ. Khớp 100%, so cả toạ độ. Chuyển ngược về CVAT gốc cũng giống hệt.
  - Đọc code thấy 4 lỗi, đã sửa và có test: quá thời gian chờ hoặc mất mạng khi đối chiếu làm lần sau import trùng; dùng nhầm file trạng thái của server khác; dùng nhầm file backup còn sót.
  - Trang Import: 3 file cùng lúc, file hỏng báo lỗi sau 60 giây (server tự thử lại), các file khác vẫn chạy.
- **23:15 Nghiệm thu:** K2 đạt (COCO, YOLO, CVAT XML; mỗi định dạng chỉ giữ loại đối tượng nó hỗ trợ). K6, K9 đạt. K8 đạt: 3 phiên ghi cùng lúc không lẫn nhãn. K10: tên cookie khác nhau; chưa đăng nhập cả hai app trong cùng trình duyệt. Preset theo dự án đạt.
- **Tốc độ tải ảnh:** server trả gói đầu sau 0,11–0,15 s; máy dev qua WiFi chỉ đạt khoảng 20 Mbit/s nên gói 5 MB mất khoảng 2 s.
- **22:46 Hết quota 5 giờ** (cấp lại 02:58). P5-4, P7-2, P4-3 đang dở. P4-3 không còn `chart.js` nên vẽ biểu đồ bằng SVG.
- **Cần chỉnh:** nút "+" ở trang project bị bóp hẹp khi cửa sổ rộng 1440.
- **23:35 Tạm dừng theo yêu cầu của bạn:** huỷ lịch hẹn 03:04, dừng 3 bộ chạy agy đang chờ quota. Code dở của P7-2 lưu ở nhánh `agy/P7-2-sam2`; P5-4 và P4-3 chưa có code. Xoá CVAT gốc dựng tạm trên máy dev (chỉ có dữ liệu mẫu). Script kiểm tra chuyển vào `dev/qc/`. App trên server vẫn chạy.

## 2026-12-29: làm nốt các task còn lại

- **18:47–19:06** Theo yêu cầu, thay agy bằng 6 agent Claude chạy song song, mỗi agent một worktree: P5-4 + giao diện P7-3, P7-2 + engine P7-3, P4-3, P5-2, P5-5, P7-1. Bạn báo hết token tuần nên 19:06 dừng 4 agent còn chạy; code của cả 6 đã commit và gộp trước đó.
- **Gộp code:** 1 xung đột (`detector-runner.tsx`), giữ cả hai phía. Sửa 1 lỗi kiểu, 1 lỗi lint.
- **Test tự động trên bản gộp:** backend `lambda_manager` 142 đạt (5 bỏ qua sẵn có), AI engine 110/110, kiểm tra kiểu, lint, build đạt.
- **Tìm ra nguyên nhân test engine lúc đạt lúc lỗi:** bài test chỉ cho 0,5 giây để đọc file model, máy bận là quá giờ. Đã nâng lên 3 giây.
- **Thử thật trên trình duyệt:** K1, K5, K7, K8 (3 tài khoản) đạt; zoom, vẽ, kéo box đúng toạ độ; lưu lỗi hiện "Save failed"; phím `w`/`y`/`u` chạy đúng.
- **JavaScript lần tải đầu:** 10,1 MB xuống 6,4 MB (giảm 37%, chỉ tiêu 40%).
- **Lên server:** bản `3d46f0f` lúc 19:20; các dịch vụ khác giữ nguyên. Tải SAM 2.1 small và YOLO-World small vào thư mục của app, có kiểm tra SHA-256.
- **Thử thật trên server:** SAM bấm điểm và khoanh hộp, tìm bằng chữ, batch 2 task, hoàn tác về đúng 14 nhãn.
- **Vá sau khi thử:** SAM mặc định bấm điểm; giữ 3 model cùng lúc (trần VRAM không đổi); ô tích bị lệch trong hộp thoại batch.
- **Bản v1.1.0** (`c86143c`) đưa lên server lúc 19:26.
- **Quy ước mới của bạn:** mỗi bản vá một commit, đánh dấu từng mốc, cập nhật lớn thì sửa README và ra bản mới.

## 2026-12-29 đến 30: v1.2.0, sửa theo review của bạn

- **Kế hoạch:** `docs/11-ke-hoach-v1.2.md`, 16 việc. agy làm xong 2 việc rồi hết quota 5 giờ; phần còn lại do agent Claude Sonnet làm theo yêu cầu của bạn.
- **Test trên bản gộp:** engine 351, lambda_manager 143 (5 bỏ qua), iam 33, organizations 4, access_tokens 4, AI engine 116, user và mã model trên PostgreSQL 29; kiểm tra kiểu, lint, build đạt. `dataset_manager` 93 (58 bỏ qua) chạy trước khi gộp luồng 4.
- **Thử trên trình duyệt:** bảng label, màn hình label, trang Users, mọi trang ở hai giao diện, gợi ý nhãn với model thật. Script ở `dev/qc/`.
- **Lên server:** bản `04a0b00` lúc 23:50; các dịch vụ khác giữ nguyên; backup trước khi cập nhật.
- **Tốc độ chuyển ảnh:** trung vị 50 ms, có model gợi ý 54 ms.

| Lỗi | Nguyên nhân | Xử lý |
| :-- | :-- | :-- |
| Commit merge R2 chứa dấu xung đột | Lệnh merge và lệnh commit kế tiếp nằm chung một lần chạy | Sửa ngay trong commit chưa đẩy đi. Từ nay kiểm tra merge xong mới commit |
| 2 commit của R4 lỗi cú pháp | Agent tách commit theo từng đoạn bị lệch dòng | Tách lại, biên dịch từng commit trước khi merge |
| 8 test `lambda_manager` hỏng sau khi gộp | Test tạo Organization qua API đã đóng | Tạo thẳng trong database, giữ nguyên phần kiểm tra quyền |
| Ô mã model mất chữ và lỗi khi lưu hỏng | Bước đồng bộ chạy lại lúc trả giá trị cũ | Chỉ đồng bộ khi giá trị thật sự đổi |
| `atin_project` không còn trên app | Bị xoá lúc 19:54 từ máy này, ngoài các lệnh của Claude | Đã báo bạn; còn trong backup 19:30 |

## 2027-01-02: v1.3.0, làm nốt các điểm còn mở

- **Cách làm:** Claude viết phần lớn; agy làm nhớ zoom, thanh trạng thái audio và báo lỗi file hỏng, Claude đọc lại và sửa.
- **Tính năng:** re-autolabel từ ảnh đang mở tới ảnh N, nhớ zoom, điểm tin cậy cho tag, phím `y` được lưu, gợi ý hiện lại sau Undo, chọn mask và skeleton theo hình.
- **Dọn:** bỏ test Cypress và CI của CVAT, bỏ IP nội bộ khỏi file (lịch sử git giữ nguyên), cập nhật `cvat/schema.yml`.
- **Thử thật trên server:** quay lui bản trước 44 giây; GPU chạy liên tục 4 phút, CVAT cũ không chậm đi; zip hỏng báo lỗi sau 1 giây; đổi mật khẩu đăng xuất phiên khác.

| Lỗi | Nguyên nhân | Xử lý |
| :-- | :-- | :-- |
| Import sai label chờ cả phút mới báo | Lỗi dữ liệu cũng bị coi là lỗi tạm thời và thử lại | `ValueError` không thử lại nữa; lỗi kết nối và khoá vẫn thử lại |
| Một test export hỏng khi chạy chung | Test mới chạy worker trong tiến trình test, để lại bộ xử lý tín hiệu | Chặn cài bộ xử lý đó trong test |
| Lệnh chạy nền bị dừng lúc 22:47 | Máy dev gần hết RAM (2 luồng agy, build giao diện và deploy cùng lúc) | Chạy tuần tự phần nặng |
| Vài test hỏng lúc 23:19 | Máy dev dùng pin nên ngủ 11 phút | Chạy lại, đạt |
| `--rollback` không quay về được bản cách hai đời khi database đã đổi | Script chỉ tìm backup gắn trực tiếp với bản đó | Lấy backup mới nhất có cùng cấu trúc database; đã thử thật về v1.2.0 trong 52 giây |

- **Bản v1.3.0** (`4cec86e`) lên server lúc 00:17 ngày 03/01. Test backend đạt hết, 24 test giao diện đạt; mọi trang ở hai giao diện không lỗi; chuyển ảnh trung vị 48 ms.
- **Dọn server:** đã xoá 5 task, 1 project và 3 tài khoản QC. Giữ model `qc_model_yolo26_person` vì `subset01` đang dùng. Lần thử sau cần tạo lại tài khoản và dữ liệu QC.
