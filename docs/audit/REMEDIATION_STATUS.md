# IELTS OS — trạng thái sửa lỗi và phát hành

Ngày 2026-11-29. Mã đã được triển khai lên Vercel production (commit ứng dụng `e7e508e`), với smoke test `/` và `/api/health` trả 200. **Đây không phải xác nhận production đã an toàn**: Firebase rules/schema migration chưa triển khai. [Audit gốc](AUDIT_REPORT.md) mô tả phát hiện trước sửa; [kế hoạch chuyển dữ liệu](SECURITY_MIGRATION.md) và [runbook](OPERATIONS_RUNBOOK.md) mô tả các bước chưa triển khai.

| Phát hiện | Trạng thái local | Việc còn lại để đóng |
|---|---|---|
| SEC-01, SEC-02 — đọc chéo dữ liệu, sửa điểm/coins | **Chưa đóng (P0)**. Có planner offline và rules đích chưa kích hoạt. Rules đang dùng vẫn có shared workspace. | Chuyển API/client sang dữ liệu theo UID, chấm điểm và giao dịch phía server; kiểm Firebase Emulator, staging, backup/restore rồi mới bật rules đích. |
| DATA-01 — merge mất học viên | Đã sửa logic merge: giữ bản ghi server, chỉ xóa khi có marker rõ ràng; thêm kiểm thử. | Kiểm thử Firestore Emulator và dữ liệu nhiều thiết bị trước triển khai. |
| AUTH-01 — API guard lỏng | Đã yêu cầu Firebase token; endpoint giáo viên cần custom claim hoặc email allow-list rõ ràng. | Xác minh claim/allow-list thực tế trên staging. |
| SYNC-01 — hydrate từ cache/lỗi listener | Đã chỉ cho phép ghi sau snapshot server hợp lệ, hiển thị lỗi và thử lại. | Kiểm thao tác Edge normal/InPrivate và offline trên staging; nguyên nhân sự cố Edge ban đầu chưa được xác nhận. |
| AUTH-02 — state/async lẫn tài khoản | Đã reset state và gắn UID/epoch cho tác vụ async, replay, retry. | Kiểm chuyển tài khoản trong browser với dữ liệu staging. |
| REL-01 — lỗi storage | Đã bắt các lỗi truy cập localStorage/sessionStorage ở các luồng chính, báo tình trạng lưu local. | Kiểm profile chặn storage trên Edge. |
| DATA-02 — journal cũ | Không tự xóa journal quá tuổi/số lần thử; chỉ tự phát lại intent đủ điều kiện. | Thiết kế luồng khôi phục thủ công cho các intent còn giữ. |
| API-01 — lỗi import socket | Đã sửa import. | Kiểm endpoint thực tế trên staging. |
| AI-01 — quota trong từng process | Đã thêm hạn mức ngày theo UID/toàn hệ thống qua Firestore transaction, hóa đơn idempotent cho generation, giới hạn kích thước request. | Cấu hình quota/alert provider và kiểm khi nhiều instance thực; counter là đơn vị request, không phải chi phí USD. |
| OPS-01 — backup chưa xác minh | Có runbook và yêu cầu restore thử. | Thực hiện export/restore staging; chưa xác minh backup hiện có. |
| ARCH-01, PERF-01 — monolith/bundle | Tách WritingFeedback lazy; main bundle giảm trong build thử. | Tách thêm module theo kế hoạch; đo trên thiết bị thật. |
| TEST-01 — fixture/network | Đã sửa fixture parser/provider và DNS mock cho bộ test local. | Bổ sung integration browser/rules trên staging. |
| DEP-01 — dependency cũ | Đã pin bộ runtime và thử cài vào venv mới trên Windows Python 3.14. | Kiểm build Docker Python 3.11, vulnerability scan và triển khai staging. |

Kiểm thử local dùng fixture/mock; không gọi AI trả phí hoặc ghi Firestore thật. `firestore.secure.rules` chưa được chọn trong `firebase.json`. Không bật file rules này trước khi hoàn tất chuyển client/API theo kế hoạch vì sẽ làm gián đoạn học viên. Không coi các sửa đồng bộ ở client là ranh giới bảo mật: rules hiện tại vẫn cần thay.
