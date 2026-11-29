# Security migration — chuẩn bị local, chưa kích hoạt

Không deploy `firestore.secure.rules` ngay. Client hiện vẫn dùng workspace/catalog cũ; bật rules đích trước khi chuyển API/client sẽ chặn học viên. SEC-01/02 **chưa được đóng** chỉ nhờ có file rules mới.

## Phạm vi đã có

- `tools/prepare_security_migration.py` là planner offline, không import Firebase, không có cloud connection, không có thao tác delete/apply.
- Input gồm snapshot workspace/quizzes, Auth mapping `{uid,email}`, drafts và vocabulary nếu có. Planner dừng toàn bộ nếu thiếu/đụng UID, email, student ID hoặc owner; không đoán ownership.
- Output gồm digest nguồn/plan, số lượng tài liệu, per-UID student views, nội dung đề theo audience/publication và bản đề riêng giữ answer keys. Answer/explanation/passcode bị bỏ khỏi cây dữ liệu đề dành cho học viên, kể cả sections lồng nhau.
- `firestore.secure.rules` là target schema với ownership theo UID và teacher custom claim. Student không được ghi trực tiếp profile/scores/rewards. Server commands phải tính và xác nhận các giá trị này.
- Local unit tests kiểm isolation, nested key removal, fail-closed mapping, publish/audience và tính deterministic/non-destructive. Đây **không phải** test Firebase Rules Emulator hoặc acceptance của client mới.

## Chạy offline

```powershell
.\.venv\Scripts\python.exe tools/prepare_security_migration.py --input C:\private\staging-snapshot.json --output C:\private\staging-migration-plan.json
.\.venv\Scripts\python.exe -m unittest discover -s tests -p "test_security_migration.py"
```

Hai đường dẫn trên là ví dụ cho bản export tổng hợp hoặc fixture staging, không phải file đã có trong repo. Output chứa dữ liệu nhạy cảm; đặt ngoài Git, giới hạn quyền đọc. Stdout chỉ có counts/hash; không chia sẻ raw plan/HAR/token lên chat. Planner không ghi đè output đã tồn tại, không xóa snapshot nguồn.

## Trước khi bật target schema

1. Tạo staging, provision 2 synthetic students và teacher custom claims; bật Admin authentication cho API bằng credentials riêng staging.
2. Export snapshot nguồn và kiểm restore trên staging trước khi đổi schema. Lưu nguồn+digest để rollback dữ liệu; localStorage không phải backup server.
3. Chuyển student reads sang per-UID views và catalog đã redact; thêm server-authoritative attempt start/submit/review, scoring, reward/purchase/gacha và append-only receipt. Không lấy kết quả/coin delta từ client làm authoritative.
4. Chuyển Writing drafts/vocab sang UID paths, giữ legacy recovery có xác minh owner. Chuyển Live Arena sang own-session commands. Kiểm old client bị từ chối thay vì fallback về permissive shared document.
5. Chạy Emulator Suite với allow/deny cho anonymous/A/B/teacher; cần Java/runtime và harness, chưa chạy trong phiên chuẩn bị này. Chạy toàn bộ exam lifecycle, Quest, rewards, offline/reconnect và profile Edge.
6. So sánh baseline/plan/applied counts và digests; giữ source read-only trong rollout. Chỉ đổi `firebase.json` sang rules đích sau khi client/API và regression đều sẵn sàng.

## Rollback và acceptance

Rollback release code không được mở lại shared document cho tất cả users. Có maintenance/read-only window và đường restore đã kiểm. Không tự xóa legacy data sau migration; chỉ GC khi mọi client version cũ bị chặn, receipts/retention đã thống nhất và backup được xác minh.

SEC-01/02 chỉ đóng sau khi chứng minh: student A không get/list/write/delete dữ liệu B; đáp án không được trả trước authorized submission/review; score/coin/reward không giả mạo được; teacher và student hợp lệ vẫn dùng đầy đủ chức năng; không mất drafts/vocab/attempts khi nâng cấp.
