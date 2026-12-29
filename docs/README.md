# ATIN Label: kế hoạch xây dựng (bản 3)

- **Cập nhật:** 2026-12-27. **Trạng thái:** đã duyệt, đang làm, tạm dừng 23:35. Tình trạng và việc còn lại: [10-tinh-trang-va-viec-con-lai.md](10-tinh-trang-va-viec-con-lai.md).
- **Tên "ATIN Label"** là tên tạm, đổi được ở một chỗ (2.1).

## 1. Hướng mới

**Xây một ứng dụng gán nhãn thứ hai, chạy song song với CVAT**, lấy source này làm nền. CVAT hiện tại không bị sửa, không bị dừng. Khi app mới xong, team export từ CVAT rồi import sang.

| | CVAT hiện tại | ATIN Label |
| :-- | :-- | :-- |
| Vai trò | Giữ nguyên | App mới của team |
| Địa chỉ | `192.168.1.183:8080` | `192.168.1.183:8088` |
| Thư mục trên server | `/mnt/atin/cvat` | `/mnt/atin/atinlabel` |
| Database, file, tài khoản | Của CVAT | **Riêng hoàn toàn** |
| Autolabel | Nuclio + model-hub cũ | Engine AI riêng, không có Nuclio |

Lợi ích: không rủi ro với dữ liệu team, không cần migration cho dữ liệu cũ, được tự do đổi giao diện và gỡ module.

**Vì sao vẫn dựa trên source này, không viết từ số 0:** phần canvas, định dạng export và lưu nhãn đã chạy tốt; viết lại sẽ mất rất nhiều công mà team không thấy khác biệt. App mới vẫn cần **build Docker một lần** trên server, nhưng gói trong một lệnh `./deploy.sh`.

## 2. Ai làm gì

| Vai trò | Người | Việc |
| :-- | :-- | :-- |
| Chủ sản phẩm | Bạn | Duyệt plan, thử ở các mốc M1–M3, chạy lệnh trên server |
| BA, QC, điều phối | Claude | Giao việc cho `agy`, đọc diff, chạy test, commit hoặc trả lại sửa |
| Viết code | `agy` | Làm từng task được giao |

Cách gọi `agy`, chờ quota 5 giờ và chạy tiếp: [09-dieu-phoi-agy.md](09-dieu-phoi-agy.md).

## 3. Các phase

Không đặt hạn 24h. Mỗi phase chỉ đóng khi đạt nghiệm thu.

| Phase | Tài liệu | Kết quả | Mốc bạn xem |
| :-- | :-- | :-- | :-- |
| 0 | [01-nen-tang.md](01-nen-tang.md) | Git, bộ chạy `agy`, môi trường dev, số đo gốc | |
| 1 | [02-tach-app-va-tinh-gon.md](02-tach-app-va-tinh-gon.md) | App độc lập, gỡ 4 module và Nuclio | |
| 2 | [03-autolabel-nhanh-va-an-toan.md](03-autolabel-nhanh-va-an-toan.md) | Autolabel nhanh, không mất nhãn | |
| 3 | [04-quan-ly-model.md](04-quan-ly-model.md) | Thêm/sửa/test/xoá model trên web | **M1** |
| 4 | [05-giao-dien-va-thong-ke.md](05-giao-dien-va-thong-ke.md) | Giao diện mới, thống kê project/task/job | **M2** |
| 5 | [06-editor.md](06-editor.md) | Re-autolabel trên ảnh, hết lag | **M3** |
| 6 | [08-chuyen-du-lieu-va-phat-hanh.md](08-chuyen-du-lieu-va-phat-hanh.md) | Import từ CVAT, chạy trên server | **Team dùng thử** |
| 7 | [07-ai-nang-cao.md](07-ai-nang-cao.md) | SAM 2, tìm bằng chữ, chạy hàng loạt | |

Làm đủ cả 8 phase; Phase 6 trước Phase 7 để team dùng sớm. Bằng chứng cho các vấn đề cần sửa: [00-review.md](00-review.md).

## 4. Quyết định cần bạn xác nhận

Đã chốt: cả team dùng; gỡ Quality control, Consensus, Webhooks, Analytics; app riêng; Claude điều phối `agy`.

| # | Câu hỏi | Đề xuất |
| :-- | :-- | :-- |
| D1 | Quyền của `agy` | Chế độ `auto` + danh sách lệnh được phép, giới hạn trong thư mục này. **Không** dùng `--dangerously-skip-permissions` |
| D2 | Hết quota Gemini thì sao? | **Chờ reset**. Không tự chuyển sang nhóm Claude/GPT của `agy` |
| D3 | Tên app, cổng | "ATIN Label", `8088` |
| D4 | Ai đo GPU thật? | Máy này không có GPU NVIDIA, tôi không có quyền vào server. Đề xuất: tôi viết sẵn script, **bạn chạy trên server** rồi gửi kết quả |
| D5 | Bật Docker Desktop | Cho phép tôi bật khi cần, và cài Node.js trong container thay vì trên máy |
| D6 | Ngôn ngữ giao diện | Giữ tiếng Anh cho phần cũ và mới, để khỏi lẫn lộn |

## 5. Kiến trúc

```text
Trình duyệt ─► traefik :8088 ─┬─► UI
                              └─► API ─► Postgres, Redis, Kvrocks, OPA (riêng)
                                   └─► Worker autolabel ─► AI engine ─► GPU
```

Compose dự kiến 11 service: `db`, 2 Redis, `opa`, `server`, `worker_main`, `worker_annotation`, `worker_chunks`, `ui`, `traefik`, `ai_engine` (phát triển từ `model-hub`).

## 6. Rủi ro chính

| Rủi ro | Cách xử lý |
| :-- | :-- |
| Hai app chung một GPU 16 GB, có thể tranh VRAM | Giới hạn số model nạp, tự nhả model khi rảnh, đo khi cả hai cùng chạy |
| Hai app cùng địa chỉ IP dùng trùng cookie, đăng nhập app này sẽ văng app kia | Đổi tên cookie (2.2) |
| Máy dev chỉ có 16 GB RAM, trống khoảng 67 GB đĩa | Chỉ chạy service cần thiết; build UI riêng; dọn image cũ do dự án này tạo |
| `agy` làm sai hoặc làm lan man | Task nhỏ, QC từng diff, chỉ Claude được commit |
| Không nhận được bản vá của CVAT gốc | Giữ tag `baseline`, ghi lại phần đã sửa để vá tay khi cần |

Giữ `LICENSE` (MIT) và ghi rõ "dựa trên CVAT" trong trang About.
