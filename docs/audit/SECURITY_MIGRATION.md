# Security migration — chuẩn bị local, chưa kích hoạt

Không deploy `firestore.secure.rules` ngay. Client hiện vẫn dùng workspace/catalog cũ; bật rules đích trước khi chuyển API/client sẽ chặn học viên. SEC-01/02 **chưa được đóng** chỉ nhờ có file rules mới.

## Phạm vi đã có

- `api/security_projection.py` chứa projection core thuần, import được từ Vercel API; `tools/prepare_security_migration.py` là CLI offline cho core này. Không import Firebase, không có cloud connection hoặc thao tác delete.
- `build_refresh_plan` trong core chỉ tính replacement/tombstone diff cho student root và exam content từ snapshot hiện tại; không ghi cloud. Caller phải cung cấp Auth mapping lấy từ Admin, teacher claim đã xác minh, snapshot workspace/catalog nhất quán và đầy đủ existing student documents.
- `api/student_projection_refresh.py` cung cấp Admin transaction refresh có giới hạn, hiện chưa được nối route/trigger hoặc chạy trên Firestore thật. Nó chỉ cập nhật field giáo viên quản lý trên root, giữ server-owned profile counters/results/receipts/progress. Cần kiểm transaction, Auth mapping và old-client behavior trên Emulator/staging trước khi dùng.
- `tools/apply_security_migration.py` chỉ hợp nhất plan vào **một file export offline mới**; mặc định dry-run. Không xác thực Google credentials, không ghi Firestore. Marker project/service account trong export chỉ là chốt chống dùng nhầm file, không thay thế xác thực cloud.
- Input gồm snapshot workspace/quizzes, Auth mapping `{uid,email}`, drafts và vocabulary nếu có. Planner dừng toàn bộ nếu thiếu/đụng UID, email, student ID hoặc owner; không đoán ownership.
- Output gồm digest nguồn/plan, số lượng tài liệu, per-UID student views, nội dung đề theo audience/publication và bản đề riêng giữ answer keys. Answer/explanation/passcode bị bỏ khỏi cây dữ liệu đề dành cho học viên, kể cả sections lồng nhau.
- Per-UID view còn chứa Quest assignment/progress, real exam package, lịch học, gift/reward catalog, link, thông báo và Live Arena của đúng học viên. Planner từ chối audience lạ, owner mồ côi và đề được Quest/package tham chiếu nhưng không thuộc audience đó. Writing draft giữ ID composite `writingDraftKey(email, quizId, attemptId)` ở đường dẫn UID.
- Package policy đầy đủ nằm trong `ielts_private_packages/{id}`; root lưu `packageAttemptCounts` từ số `realExamAttemptId` riêng biệt đã có. Result có package ID nhưng thiếu attempt ID sẽ chặn migration để tránh đếm thiếu.
- `firestore.secure.rules` là target schema với ownership theo UID và teacher custom claim. Student không được ghi trực tiếp profile/scores/rewards. Server commands phải tính và xác nhận các giá trị này.
- `exam_content` không mở direct Firestore read cho student: đề đã rút lại có thể còn nằm trong per-UID projection cũ. Bootstrap và attempt API đọc bản đề giáo viên hiện tại qua Admin để kiểm active/audience. Bootstrap chỉ trả metadata cho đề có passcode hoặc lịch mở; `POST /api/student/exams/{id}/content` kiểm lịch/passcode rồi mới trả câu hỏi đã bỏ đáp án. Attempt start cũng kiểm lịch/passcode. Browser chưa gọi endpoint mới nên luồng đề khóa chưa được chấp nhận.
- Local unit tests kiểm isolation, nested key removal, fail-closed mapping, publish/audience và tính deterministic/non-destructive. Đây **không phải** test Firebase Rules Emulator hoặc acceptance của client mới.

## Chạy offline

```powershell
.\.venv\Scripts\python.exe tools/prepare_security_migration.py --input C:\private\staging-snapshot.json --output C:\private\staging-migration-plan.json
$digest = (Get-Content C:\private\staging-migration-plan.json -Raw | ConvertFrom-Json).sourceSha256
.\.venv\Scripts\python.exe tools/apply_security_migration.py --source C:\private\staging-snapshot.json --plan C:\private\staging-migration-plan.json --staging-export C:\private\staging-firestore-export.json --output C:\private\staging-target-export.json --expected-source-sha256 $digest --staging-project ielts-staging --service-account-email migration@ielts-staging.iam.gserviceaccount.com
# Sau khi kiểm dry-run, thêm --apply để tạo file target mới. Lặp lại cùng plan/output là no-op.
.\.venv\Scripts\python.exe -m unittest discover -s tests -p "test_security_migration.py"
```

Các đường dẫn là ví dụ cho fixture/export staging, không phải file đã có trong repo. Export offline dùng dạng `{ "projectId": "ielts-staging", "serviceAccountEmail": "migration@ielts-staging.iam.gserviceaccount.com", "documents": { "path/id": {...} } }`. Input snapshot cần `liveArena.sessions` nếu muốn di chuyển Live Arena. Output chứa dữ liệu nhạy cảm; đặt ngoài Git, giới hạn quyền đọc. Stdout chỉ có counts/hash; không chia sẻ raw plan/HAR/token lên chat. Apply từ chối destination collision, không ghi đè output khác nội dung, không xóa snapshot nguồn. File target chỉ là vật liệu để kiểm tra/restore staging; việc import vào cloud đòi hỏi bước riêng và phê duyệt rollout.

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
