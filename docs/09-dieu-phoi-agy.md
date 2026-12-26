# 09. Claude điều phối `agy`

## Vòng lặp mỗi task

```text
Claude viết đề bài ─► kiểm tra quota ─► agy làm ─► Claude đọc diff + chạy test
                          │ hết quota              │ đạt: commit, task kế
                          └─ chờ reset, chạy tiếp   └ lỗi: trả lại agy (tối đa 3 vòng)
```

Sau 3 vòng vẫn lỗi: Claude tìm nguyên nhân, chia nhỏ task hoặc tự sửa phần khó và ghi rõ vào report. Chỉ hỏi bạn khi cần thay đổi yêu cầu.

## Bộ chạy `dev/agy/run.py`
Đã kiểm tra trên máy này (`agy` 1.6.4): có chế độ không tương tác `-p`, `--output-format json`, chạy tiếp phiên cũ bằng `--conversation <id>`, và `agy usage --json` trả phần quota còn lại cùng giờ reset.

1. **Trước mỗi task:** đọc quota 5 giờ và quota tuần. Còn dưới 15% thì chưa bắt đầu task mới.
2. **Chạy:** gọi `agy` với đề bài; lưu `conversation_id`, log và trạng thái vào `dev/agy/state/`.
3. **Hết quota giữa chừng:** giữ nguyên code dở, chờ tới `reset_time` cộng 2 phút, đọc lại quota, rồi tiếp tục **đúng phiên cũ**: "kiểm tra `git diff`, làm nốt phần còn lại". Hết quota tuần cũng xử lý như vậy, và báo bạn vì phải chờ lâu.
4. **Lỗi khác** (mạng, đăng nhập): thử lại 2 lần rồi dừng và báo, không nhầm với hết quota.
5. **Nhiều phiên song song**, mỗi task một git worktree trong `dev/agy/worktrees/` (`dev/agy/start.sh`). Chỉ chạy cùng lúc các task không sửa cùng file; Claude merge từng nhánh sau khi QC.

Cách `agy` báo hết quota giữa chừng **chưa được quan sát thực tế**; bộ chạy sẽ đối chiếu với `agy usage` thay vì chỉ dựa vào thông báo lỗi.

## Điều kiện để chạy liên tục
- Máy bật, không ngủ, có mạng, và **phiên Claude Code này còn mở**.
- Phiên bị đóng hoặc máy khởi động lại: không mất việc. Mở lại và nhắn "tiếp tục"; Claude đọc `dev/agy/state/` và git để làm tiếp.
- Claude cũng có giới hạn sử dụng riêng. Nếu chạm giới hạn đó, việc dừng tới khi bạn mở lại.

## Quyền hạn
- `agy` chỉ làm trong thư mục này, theo danh sách lệnh được phép: đọc/sửa file, test, build, `docker compose` của project dev.
- Cấm: `git push`, `git reset --hard`, xoá volume, SSH, đọc `.env`, cài phần mềm lên Windows.
- Nếu chế độ `auto` không chạy được khi không có người bấm duyệt, Claude dừng và hỏi bạn, **không** tự bật chế độ bỏ qua quyền.
- Chỉ Claude commit, sau khi QC. Mỗi task một commit, dễ quay lui.

## Đề bài gửi `agy`

```text
Task <mã>: <tên>
Đọc: docs/<file>.md mục <x>, và các file <...>
Kết quả cần có: <...>
Ngoài phạm vi: <...>
Nghiệm thu: chạy <lệnh>, dán kết quả thật.
Không commit. Không sửa file ngoài phạm vi. Nếu plan sai so với code: dừng và giải thích.
```

## Tiêu chuẩn QC
Diff đúng phạm vi · test chạy lại đạt · có test cho lỗi vừa sửa · không giảm quyền kiểm soát truy cập · không mất dữ liệu · số đo tốc độ có trước và sau. Test không chạy được thì ghi "chưa kiểm chứng", không ghi đạt.

Báo cáo ở `docs/reports/phase-N.md`. Claude báo bạn khi: xong một phase, tới mốc M1–M3, chờ quota lâu, hoặc cần quyết định.
