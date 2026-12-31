# Gateway Mentor Kit cho Claude Code

Biến Claude Code từ người code hộ thành mentor: hỏi, phản biện, review, bắt bạn chứng minh.

## Cài đặt

1. Giải nén, rồi chạy `sh install.sh /đường/dẫn/tới/repo`. Script không ghi đè file nào của bạn.
2. Tải PRD về dạng Markdown và lưu thành `docs/PRD.md`.
3. Mở Claude Code trong repo và chấp nhận tin cậy thư mục. Gõ `/hooks` để thấy hai hook, `/agents` để thấy bốn agent.
4. Commit bộ kit lên nhánh main trước khi mở ticket đầu tiên.

## Một ticket đi qua các bước

| Bước | Lệnh | Bạn phải làm |
| --- | --- | --- |
| 1 | `.mentor/new-ticket.sh TICKET-01` (trong terminal) | Viết decision note bằng tiếng Anh |
| 2 | `/ticket-start` | Trả lời câu hỏi, lấp chỗ hổng trong thiết kế |
| 3 | `/debate` | Bảo vệ thiết kế bằng tiếng Anh, 3 vòng, có 1 lập luận cố ý yếu |
| 4 | Tự code, `/hint` khi kẹt | Mỗi lần chỉ nhận một mức gợi ý |
| 5 | `/mentor-review` | Trả lời từng lỗi: sửa, phản đối, hoặc để sau, kèm lý do |
| 6 | `/break-it` | Dự đoán trước, rồi mới chạy và ghi số đo |
| 7 | `/ticket-done` | Thi vấn đáp, chấm theo rubric |

`/mock-interview` dùng bất cứ lúc nào, hợp lý nhất là sau mỗi 2 đến 3 ticket.

## Có gì bên trong

- **Hook `ownership_guard`**: chặn Claude ghi vào code lõi, migration, decision note và số đo. Danh sách nằm ở `.mentor/ownership.txt`, chỉ bạn sửa được.
- **Hook `session_brief`**: đầu mỗi phiên, báo ticket đang mở, note đã xong chưa và điểm yếu gần nhất.
- **Git hook `pre-commit`**: trên nhánh ticket, chặn commit code trong `src/main` khi note chưa xong. Chặn cả commit có dạng API key.
- **Agent**: `staff-reviewer`, `design-challenger`, `sre-breaker`, `product-reviewer`.
- **Rubric và scorecard**: 6 tiêu chí, mỗi điểm phải có bằng chứng.

## Giới hạn

- Hook kiểm tra chính xác khi Claude dùng công cụ sửa file. Với lệnh shell nó chỉ dò theo mẫu, nên vẫn có cách lách. Đây là hàng rào chống thói quen, không phải bảo mật.
- Bạn vẫn có thể copy lời giải từ một cửa sổ chat khác. Không công cụ nào chặn được việc đó.
- Mentor AI có thể sai và có thể dễ dãi. Hãy cãi lại, và đôi lúc nhờ một dev thật review.
- Rubric do bộ kit này đặt ra cho dự án, không phải chuẩn chung của ngành.
