# 04. Phase 3: Quản lý model trên web

**Mục tiêu:** thêm, sửa, test, bật/tắt, xoá model ngay trên web; không SSH, không build container.
**Phụ thuộc:** 3.4 và 3.8.

## Luồng người dùng

> Models → **Thêm model** → kéo thả `best.pt` → hệ thống tự đọc loại, nhãn, imgsz → sửa tên, ngưỡng → **Test** trên một ảnh → **Lưu** → model xuất hiện ngay trong AI Tools.

## 4.1 API trên Model Hub

| Method | Đường dẫn | Việc |
| :-- | :-- | :-- |
| POST | `/v1/uploads` | Nhận weight theo luồng vào `models/.staging/`, trả `upload_id`, SHA-256 |
| POST | `/v1/uploads/{id}/inspect` | Đọc framework, task, nhãn, imgsz |
| POST | `/v1/models` | Đăng ký từ `upload_id` + metadata |
| PATCH | `/v1/models/{name}` | Sửa tên hiển thị, conf, iou, imgsz, `enabled` |
| DELETE | `/v1/models/{name}` | Gỡ; `?delete_weights=true` chuyển weight vào `models/.trash/` |
| POST | `/v1/models/{name}/load`, `/unload` | Nạp / nhả VRAM |
| GET | `/v1/system` | GPU, VRAM, model đang nạp, dung lượng đĩa |

- Dùng lại `registry/manager.py` và phần kiểm tra tên của `scripts/add_model.py`. Chuyển logic chung vào `service/`, CLI gọi lại, không viết hai bản.
- Registry: khoá đọc-sửa-ghi. Hiện việc ghi là atomic, nhưng hai thao tác đồng thời vẫn có thể đè nhau.
- Giới hạn dung lượng qua `MODEL_HUB_MAX_UPLOAD_MB`. Kiểm tra đuôi file, chống `../`, dọn staging quá 24h.
- Đăng ký lỗi giữa chừng thì không để lại file hay bản ghi mồ côi.

## 4.2 API trên CVAT
- Thêm `/api/lambda/hub/...` chuyển tiếp tới hub; trình duyệt không bao giờ thấy URL hay API key của hub.
- **Chỉ admin** được thêm, sửa, xoá, nạp, nhả, upload. User thường chỉ xem và dùng. Viết đúng theo cơ chế quyền sẵn có (`permissions.py` + `rules/*.rego`) kèm test.
- Upload chuyển tiếp theo luồng, không đọc cả file vào RAM. Kiểm tra `client_max_body_size` (đang 1G) và timeout của Traefik, nginx, uvicorn.

## 4.3 Trang Models
Mở rộng `cvat-ui/src/components/models-page/`:
- Thẻ model: tên, loại, số nhãn, ngưỡng, trạng thái (đang nạp / sẵn sàng / tắt / lỗi).
- Hộp thoại thêm model gồm 3 bước: Upload → Kiểm tra → Lưu. Có thanh tiến độ và nút huỷ.
- Menu: Sửa, Test, Nạp/Nhả, Bật/Tắt, Thay weight, Xoá. Xoá yêu cầu gõ lại tên; mặc định giữ weight.
- Thanh trên: VRAM đã dùng, trạng thái hub.
- Hub chết: báo rõ "Model Hub không phản hồi", trang không trắng.

## 4.4 Test model
Chọn ảnh từ máy hoặc một frame của task → vẽ kết quả đè lên ảnh, hiện nhãn, độ tin cậy, thời gian. Kéo thanh ngưỡng lọc ngay ở trình duyệt: gọi model một lần với conf thấp.

## 4.5 Thay weight và phiên bản
- Thay weight tạo phiên bản mới; giữ 3 bản gần nhất; có nút quay lại bản trước.
- Nhãn thay đổi so với bản cũ: cảnh báo và yêu cầu xác nhận, vì label mapping sẽ lệch.
- Request đang chạy dùng nốt bản cũ (dựa trên bộ đếm ở 3.8).

## 4.6 Chuyển model cũ
App mới bắt đầu với danh sách model trống. Chuyển model bằng cách upload trên web, hoặc chép `models/` và `registry/models.json` từ hub cũ (chỉ đọc phía cũ).

## 4.7 Preset theo dự án
Lưu bộ "model + label mapping + ngưỡng" theo project, tự điền khi mở hộp thoại autolabel. Lưu trong DB để cả team dùng chung; Re-autolabel ở editor cũng dùng preset này.

## Cổng ra Phase 3
- [ ] Từ file `.pt` tới lần autolabel đầu tiên, không dùng terminal
- [ ] Thêm, sửa, xoá không khởi động lại container nào
- [ ] User thường gọi API quản lý nhận 403
- [ ] Upload file hỏng, trùng tên, tên có `../`, mất mạng giữa chừng: lỗi rõ ràng, không để lại rác
- [ ] Xoá model đang được một lượt autolabel dùng: bị chặn kèm thông báo

**Mốc M1:** chủ sản phẩm tự thêm một model thật và chạy autolabel trên bản dev.
