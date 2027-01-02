# Quyết định quan trọng

Do Claude ghi. "Bạn" = chủ sản phẩm quyết. "Claude" = Claude tự quyết thay bạn, có thể đổi lại.

| # | Ngày | Quyết định | Ai | Lý do |
| :-- | :-- | :-- | :-- | :-- |
| 1 | 2026-12-27 | Xây app label thứ hai, chạy riêng, không nâng cấp CVAT cũ | Bạn | Không rủi ro với dữ liệu team |
| 2 | 2026-12-27 | Gỡ Quality control, Consensus, Webhooks, Analytics | Bạn | Không dùng |
| 3 | 2026-12-27 | Tên "ATIN Label", cổng `8088` | Bạn đồng ý đề xuất | |
| 4 | 2026-12-27 | agy chỉ làm trong thư mục này | Bạn | |
| 5 | 2026-12-27 | Orchestrator Neon + Hydrogen là mặc định; hết quota thì đổi model, dùng hết mọi quota | Bạn | |
| 6 | 2026-12-27 | Được SSH `server183` để đo; không làm gì nguy hiểm khi chưa được phép | Bạn | |
| 7 | 2026-12-27 | Làm liền **tất cả các phase, 0 đến 7**, rồi mới báo; không dừng ở M1–M3 | Bạn | |
| 8 | 2026-12-27 | Dựa trên source CVAT, không viết lại từ đầu | Claude | Canvas, export, lưu nhãn đã chạy tốt |
| 9 | 2026-12-27 | Khi hết quota Gemini, dùng Claude Opus 5.5 (High) trong agy | Claude | Model mạnh nhất của nhóm quota thứ hai |
| 10 | 2026-12-27 | Chặn quyền của agy bằng hook, không bật `--dangerously-skip-permissions` | Claude | Từ chối được từng thao tác, có nhật ký ở `dev/agy/state/guard.log`. Đây là rào chống nhầm, không phải sandbox: không soi được bên trong script Python |
| 11 | 2026-12-27 | Mỗi task agy một git worktree riêng; chỉ Claude commit và merge | Claude | Diff rõ ràng, dễ quay lui. Ban đầu chỉ chạy một task một lúc; đổi theo quyết định 14 |
| 12 | 2026-12-27 | Được cài app lên server ở `/mnt/atin/atinlabel`, với điều kiện không ảnh hưởng phần khác trên máy | Bạn | Thay cho cách hiểu ban đầu của Claude là phải hỏi lại trước khi cài |
| 13 | 2026-12-27 | Trên server: chỉ ghi trong `/mnt/atin/atinlabel`, chỉ thao tác container/mạng/image tên `atinlabel*`, đặt giới hạn RAM/CPU, giới hạn VRAM, không prune, không khởi động lại Docker, chụp trạng thái dịch vụ khác trước và sau để đối chiếu | Claude | Cụ thể hoá điều kiện của quyết định 12 |
| 14 | 2026-12-27 | Chạy nhiều phiên agy song song để tận dụng quota 5 giờ | Bạn | Claude chọn các task không sửa cùng file, tối đa khoảng 4 phiên để máy 16 GB RAM không quá tải |
| 15 | 2026-12-27 | Gemini là nhóm chính; nhóm Claude trong agy chỉ dùng khi Gemini hết | Claude | Nhóm Claude cạn rất nhanh: hai task đã tốn 50% quota tuần. Vẫn dùng hết cả hai nhóm như quyết định 5 |
| 16 | 2026-12-27 | Gỡ hẳn module `growth` và xin phép nhận email quảng bá | Claude | Chỉ phục vụ lời nhắc "Star CVAT trên GitHub" |
| 17 | 2026-12-27 | Test bị bỏ qua xem như chưa chạy; phải chạy trong container có đủ thư viện | Claude | Một lỗi làm engine không khởi động được đã lọt vì test bị bỏ qua |
| 18 | 2026-12-27 | Frame video gửi model dạng JPEG 95 thay PNG | Claude | Nhanh hơn nhiều; quay lại PNG nếu đo trên GPU server lệch quá 1%. **Đã thay bằng quyết định 22** |
| 19 | 2026-12-27 | Plugin SAM kiểu cũ ngừng hoạt động cho tới SAM 2 ở phase 7 | Claude | File `decoder.onnx` không có trong mã nguồn gốc |
| 20 | 2026-12-27 | Giới hạn khi đọc file model tính theo RAM thật, không theo bộ nhớ ảo | Claude | PyTorch CUDA cần 13 GB ảo nhưng chỉ 0,44 GB RAM |
| 21 | 2026-12-27 | AI engine tắt thì app coi như chưa có model, không báo lỗi ở mọi trang | Claude | Gán nhãn tay không phụ thuộc AI; trạng thái engine sẽ hiện ở trang Models |
| 22 | 2026-12-27 | Frame video gửi model dạng BMP, thay cho JPEG 95 (quyết định 18) | Claude | JPEG làm lệch 4,2% số khung trên model thật; BMP không mất dữ liệu mà còn nhanh hơn. Đánh đổi: 6 MB mỗi frame, phù hợp khi app và AI engine ở cùng máy |
| 23 | 2026-12-27 | Đường dẫn của app khai báo bằng file, không dùng nhãn container | Claude | Traefik của CVAT cũ đọc nhãn mọi container trên server; dùng file thì nó không thấy app mới, và app mới không cần quyền đọc Docker |
| 24 | 2026-12-27 | Build trên server trong container riêng, giới hạn 8 CPU và 8 GB RAM | Claude | Server đang chạy dịch vụ AI khác; `nice` không giới hạn được việc build |
| 25 | 2026-12-27 | Dữ liệu app nằm ở `/mnt/atin/atinlabel/data` | Claude | Chỉ ghi trong thư mục bạn cho phép |
| 26 | 2026-12-27 | Cài bản đang có lên server trước khi xong hết phase | Claude | Phát hiện sớm lỗi chỉ có trên server thật và đo được GPU; các bản sau cập nhật đè bằng `deploy.sh` |
| 27 | 2026-12-27 | Tag (nhãn cho cả ảnh) không lưu điểm tin cậy | Claude | Cần thêm cột database, trong khi plan chọn không đổi |
| 28 | 2026-12-27 | Server có dữ liệu thật của team: chỉ thử trên task QC, không tắt engine để thử, kiểm tra không ai đang làm trước khi cập nhật | Claude | Tránh làm gián đoạn hoặc mất việc của team |
| 29 | 2026-12-27 | Biểu đồ thống kê vẽ bằng SVG tự viết | Claude | `chart.js` không còn trong mã nguồn; vài biểu đồ đơn giản không đáng thêm thư viện |
| 30 | 2026-12-27 | Công cụ chuyển dữ liệu dừng và hỏi khi không chắc lượt import trước đã xong chưa | Claude | Thà dừng còn hơn tạo bản trùng |
| 31 | 2026-12-29 | Dùng SAM 2.1 small và YOLO-World small | Claude | Nhẹ VRAM vì GPU dùng chung với CVAT cũ; đổi bản lớn hơn bằng một lệnh. YOLO-World là AGPL-3.0, cần xem lại nếu đưa app ra ngoài công ty |
| 32 | 2026-12-29 | Đánh số bản: v1.0.0 là bản 27/12, v1.1.0 là bản 29/12 | Claude | Bạn yêu cầu có bản release cho mỗi cập nhật lớn |
| 33 | 2026-12-29 | Không khoá tự đăng ký, không backup hằng ngày, không thử hai app cùng dùng GPU | Bạn | Bản demo; ổn định thì bạn tự gỡ CVAT cũ |
| 34 | 2026-12-29 | App lên GitHub công khai, dùng AGPL-3.0 kèm các giấy phép liên quan | Bạn | Thay cho lo ngại ở quyết định 31 |
| 35 | 2026-12-29 | Không cho xem mật khẩu; admin đặt lại hoặc tạo ngẫu nhiên và thấy một lần | Claude | Khác yêu cầu của bạn. Mật khẩu lưu dạng băm; lưu bản đọc được là rủi ro cho mọi tài khoản |
| 36 | 2026-12-29 | Giữ Django | Claude | Bạn nhờ cân nhắc. Khoảng 1,5 GB RAM, chuyển ảnh trung vị 58 ms; viết lại rất tốn mà ít lợi |
| 37 | 2026-12-29 | Gỡ Organization ở giao diện và API, giữ bảng dữ liệu | Claude | Phân quyền còn tham chiếu; trên server không có Organization nào |
| 38 | 2026-12-29 | Dùng agent Claude Sonnet thay agy cho v1.2; khi hạn mức tuần của Claude còn khoảng 50% thì dừng và hỏi bạn chọn model tiếp theo | Bạn | Đọc mức dùng bằng `claude -p "/usage"` trong PowerShell. Lúc bắt đầu: đã dùng 2% |
| 39 | 2026-12-29 | Xoá các conversation agy và Claude do Claude mở, sau khi dùng xong; điều cần nhớ ghi vào file .md trong repo | Bạn | Chỉ xoá cái có mã ghi trong `dev/agy/state` hoặc thuộc phiên của Claude |
| 40 | 2027-01-02 | Tag lưu điểm tin cậy, có migration `0112` | Claude | Thay quyết định 27 |
| 41 | 2027-01-02 | Phím `y` đổi nguồn của nhãn từ auto sang semi-auto | Claude | Lựa chọn được lưu mà không cần thêm cột; "thay nhãn auto" không xoá nhãn đã giữ |
| 42 | 2027-01-02 | Gỡ test Cypress và CI của CVAT | Bạn | Không còn khớp giao diện; thay bằng script ở `dev/qc/` |
| 43 | 2027-01-02 | Chỉ sửa IP trong file mới, không viết lại lịch sử git | Bạn | |
| 44 | 2027-01-02 | Giữ model `qc_model_yolo26_person` khi dọn dữ liệu QC | Claude | Task `subset01` của bạn đang gắn mã model này |
| 45 | 2027-01-02 | Nhánh chính là `main`, mã nguồn ở GitHub `SweetLove1643/atin_label` | Bạn | |
