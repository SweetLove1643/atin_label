# 06. Phase 5: Editor mới

**Mục tiêu:** chạy lại autolabel ngay trên ảnh, duyệt nhanh, hết lag (D1–D8 trong `00-review.md`).

```text
┌ ‹ Task 12 / Job 34 ─────── ⏮ ◀ 125/1000 ▶ ⏭ ─────────── Đã lưu ✓  [Statistics] ┐
├────┬──────────────────────────────────────────────────────┬────────────────────┤
│ Vẽ │                                                      │ AI ▾ Objects Issues│
│ ▭  │                                                      │ Model [person v3 ▾]│
│ ⬠  │                                                      │ Conf  ──●── 0.35   │
│ ✎  │                     ẢNH                              │ Chế độ [Thay auto▾]│
│ ✨ │        ┄┄ box đứt nét = kết quả AI chờ duyệt         │ [Run image  R]     │
│    │                                                      │ +12 mới  -8 cũ     │
│    │                                                      │ [Accept] [Discard] │
├────┴──────────────────────────────────────────────────────┴────────────────────┤
│ Ảnh: 1920×1080 · 23 object · 18 auto, 3 đã sửa, 2 tay · 4 dưới 0.5             │
└────────────────────────────────────────────────────────────────────────────────┘
```

## 6.1 Re-autolabel trên ảnh
Panel AI cố định bên phải, thay cho hộp AI Tools phải mở nhiều bước. Nhớ model, ngưỡng, mapping theo project.

| Chế độ | Giữ lại | Thay thế |
| :-- | :-- | :-- |
| **Thay nhãn auto** (mặc định) | Nhãn vẽ tay và nhãn auto **đã được người sửa** | Nhãn auto chưa ai sửa |
| Chỉ thêm phần thiếu | Tất cả | Không; bỏ box trùng (cùng nhãn, IoU ≥ 0,7) |
| Thay tất cả | Không | Mọi nhãn trong ảnh; phải xác nhận |

Phân biệt được nhờ `source` có sẵn: `auto` chuyển thành `semi-auto` khi người dùng sửa (`computeNewSource`, `cvat-core/src/annotations-objects/utils.ts:56`).

- Phạm vi: cả ảnh, vùng khoanh (backend đã nhận `roi`), hoặc chỉ vài nhãn.
- **Xem trước rồi mới nhận:** kết quả vẽ nét đứt, chưa vào dữ liệu. Kéo thanh ngưỡng để lọc ngay, không gọi lại model.
- Accept là **một** bước Undo. Chuyển ảnh khi chưa duyệt thì bỏ kết quả và báo nhẹ.
- Track: bản đầu không xoá hay sửa track, chỉ thay shape của ảnh; hiện thông báo nếu ảnh có track.
- Chạy cho nhiều ảnh: "từ ảnh này tới ảnh N" dùng lượt chạy nền ở Phase 2, cùng ba chế độ.

**Nghiệm thu:** test cho từng chế độ với ảnh có đủ nhãn tay, auto, semi-auto, track. Undo trả về đúng ban đầu. Lưu, F5 vẫn đúng.

## 6.2 Độ tin cậy và duyệt nhanh (B4)
Cột `LabeledShape.score` và bộ lọc theo `score` đã có, **không cần migration**.
- `_parse_anno` ghi `confidence` của model vào `score`; luồng chạy từng ảnh cũng truyền `score`.
- Tô màu theo độ tin cậy; phím tới object kém tin cậy kế tiếp, giữ, xoá.
- Lọc ảnh theo: chưa có nhãn, có object dưới ngưỡng, có issue.

**Nghiệm thu:** autolabel, lưu, F5, `score` còn nguyên; lọc `score < 0.5` đúng.

## 6.3 Hoàn tác lượt autolabel cả job/task
Dùng bản chụp ở 3.1. Nếu nhãn đã bị sửa sau lượt chạy: cảnh báo, chụp trạng thái hiện tại rồi mới khôi phục.

## 6.4 Bố cục
Thanh trạng thái ảnh ở dưới; nút Statistics mở thống kê job (5.4). Kiểm tra phím tắt mới không trùng phím cũ (`ctrl+r`, `n`, `g`, `m`, `j` đã dùng). Giữ các workspace cũ hoạt động.

# Giảm lag

**Chỉ tiêu:** ảnh đã cache chuyển trong ≤ 100 ms (p95); zoom T3 ≥ 30 FPS; JS lần tải đầu giảm ≥ 40%. Đo trước, sửa sau; thay đổi không cải thiện số đo thì bỏ.

## 6.5 Không gzip chunk (D1), làm trước vì rẻ và chắc
Đặt `Content-Encoding: identity` cho response chunk, frame, preview: `GZipMiddleware` của Django bỏ qua response đã có header này. JSON vẫn được gzip. Kiểm tra trình duyệt, SDK và request `Range` vẫn đọc đúng. Nếu header gây lỗi, viết middleware con bỏ qua theo content-type.

**Nghiệm thu:** chunk không còn `Content-Encoding: gzip`, JSON annotation vẫn còn; ghi thời gian server xử lý trước và sau.

## 6.6 Chunk tĩnh cho task mới (D7)
- Bật `CVAT_ALLOW_STATIC_CACHE=yes` và đổi mặc định của form tạo task cho phù hợp.
- Đánh đổi: tốn thêm đĩa, tạo task lâu hơn. Chỉ áp dụng task mới. Ghi dung lượng thực tế của T4 để chủ sản phẩm quyết định.

## 6.7 Tải trước thông minh (D2, D3)
Trong `cvat-core/src/frames.ts`:
- Rảnh thì tải trước chunk kế tiếp ngay, không chờ qua nửa chunk. Đi lùi thì tải trước chunk phía trước.
- Nhảy xa: huỷ yêu cầu tải trước đang chạy bằng `AbortController`, ưu tiên frame người dùng cần.
- Giữ trần cache giải mã 2 GB hiện có. Dữ liệu tải trước không được đẩy chunk đang xem ra khỏi cache.

**Nghiệm thu:** T4: giữ phím `F` qua 200 frame, đếm số lần phải chờ trước và sau. Nhảy ngẫu nhiên 50 lần: không hiện sai frame, không treo.

## 6.8 Canvas (D4, D5)
Trong `cvat-canvas/src/typescript/canvasView.ts`:
- `setupObjects`: dùng `Set` thay cho `includes`.
- Zoom: gộp nhiều sự kiện cuộn vào một `requestAnimationFrame`.
- Nét vẽ: thử `vector-effect: non-scaling-stroke` để khỏi cập nhật `stroke-width` từng shape. Lưu ý phần tử cha đang dùng CSS `transform`; kiểm tra trên Chrome và Firefox, không đúng thì dùng biến CSS như hai biến `--cvat-selection-*` sẵn có.
- Chữ: đọc hết `getBBox` rồi mới ghi, không xen kẽ. Chỉ cập nhật chữ đang hiện.

**Nghiệm thu:** so FPS trên T3. Kiểm tra tay: vẽ, kéo, đổi cỡ, xoay box; polygon, mask, skeleton; xoay ảnh; ở zoom 10%, 100%, 800%.

## 6.9 Tách bundle (D6)
`React.lazy` + `Suspense` cho từng route trong `cvat-app.tsx`. Canvas 3D, audio, trình soạn markdown, biểu đồ chỉ tải khi cần. Giữ cho plugin SAM (`dependOn: 'cvat-ui'`) hoạt động.

**Nghiệm thu:** so dung lượng JS lần tải đầu. Mở trực tiếp từng URL và F5 đều được.

## 6.10 Giảm render thừa
Dùng React Profiler khi chuyển frame và khi rê chuột qua object. Chỉ sửa component render lại mà props không đổi. Danh sách object đã có virtual list, không làm lại.

## 6.11 Thao tác thoải mái hơn
- Tự lưu mặc định bật, mỗi 2 phút (hiện tắt, 15 phút). Chỉ gửi khi có thay đổi.
- Hiện trạng thái "Đã lưu / Đang lưu / Lưu lỗi".
- Nhớ công cụ, nhãn, mức zoom gần nhất.

## Cổng ra Phase 5
- [ ] Bảng trước/sau cho mọi chỉ tiêu, cùng máy, cùng trình duyệt
- [ ] Không lỗi console; dùng liên tục 30 phút, bộ nhớ không tăng mãi
- [ ] **Mốc M3:** chủ sản phẩm gán nhãn thử trên dữ liệu thật
