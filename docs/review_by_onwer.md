Đây là những review của tôi sau khi tôi đã xem xong toàn bộ tình trạng hiện tại, bạn cần xem ưu và nhược điểm của tôi đánh giá từ đó lên plan để sửa chữa những nhược điểm, nhằm cải thiện repository hiện tại.
1. Các câu trả lời của tôi đối với câu hỏi của bạn (nếu có):
- Không cần khóa tự đăng ký, ai mở địa chỉ app thì cũng có thể tạo tài khoản.
- Không cần backup hằng ngày, đây chỉ là bản demo.
- Hiện tại chỉ cần cải thiện Atin Label, nếu ổn định thì tôi sẽ tự remove CVAT bản cũ để chuyển sang bản mới.
- App này tôi chỉ public lên github của tôi, hãy đính kèm AGPL-3.0 và các license liên quan nếu cần thiết.
2. Ưu điểm
- Cơ chế quản lý Models khá tốt, rõ ràng, dễ quản lý, cơ chế ready và loaded, enable/disable khá dễ dùng.
- App có vẻ mượt hơn CVAT gốc một chút, có giao diện sáng tối dễ thay đổi.
3. Nhược điểm
- Bạn có thể remove các phần không sử dụng để app gọn nhẹ hơn như:
+ Phần Advanced configuration và Quality trong phần tạo task hoặc project mới.
+ Thiết kế lại phần khởi tạo label sao cho hợp lý trong phần basic configuration khi tạo task hoặc project mới.
+ Xóa các icon liên kết đến trang chủ của CVAT.
+ Rút gọn phần settings, chỉ cần giữ lại những gì cơ bản, cần thiết cho việc label cơ bản.
+ Xóa phần Organization, xóa những thông tin gì liên quan tới CVAT trong app này.
+ Thiếu một page quản lý những tài khoản trong app dành cho tài khoản admin, chỉ cần xây dựng nó trong thanh menu, admin có quyền CRUD với các user khác, có quyền xem/sửa mật khẩu của các tài khoản khác.
+ Cân nhắc việc sử dụng Django cho app, nếu nặng quá thì có thể chuyển sang công nghệ khác.
- Trong giao diện chính cho việc label:
+ Thanh taskbar bên cạnh có quá nhiều chức năng không sử dụng tới có thể cần nhắc để remove, đa số là các chức năng từ draw points đi xuống.
+ Xóa các chế độ label như: stardard, review, single shape,... chỉ giữ lại 1 kiểu duy nhất.
+ Một số giao diện có chế độ filters, có thể xóa nếu không cần thiết.

- Mỗi Model đã add vào app đều cần có một uuid khoảng 5 chữ số, mỗi Project/Task đều có thể apply model dựa vào uuid này, thêm một box text ngay dưới chỗ "assigned to". Khi một Project/Task được apply một uuid model, khi mở một ảnh để label, model được apply sẽ predict trên toàn bộ ảnh và gắn nhãn vào tấm ảnh đang mở, người dùng có thể apply all hoặc reject all (cần xây dựng button ngay cạnh chỗ undo & redo), hoặc người dùng có thể apply một số object được label ưng ý (nhãn nào được apply thì mới được save, còn không thì loại bỏ tất cả).
