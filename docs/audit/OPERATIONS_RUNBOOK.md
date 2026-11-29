# Operations runbook — cần kiểm chứng staging/cloud

## Khi profile hiển thị zero

Dừng thao tác ghi từ profile bị lỗi. Giữ nguyên IndexedDB/localStorage, kiểm pending attempts/drafts/journals trước khi reload/đăng xuất. Thu thập metadata UID/project/origin/build, `fromCache`, `hasPendingWrites`, exists/count và error code tại máy; không thu token hoặc nội dung học viên. Đối chiếu server bằng tài khoản operator có quyền read. Theo `INCIDENT_EDGE_ZERO_DATA.md`; không coi InPrivate là permanent fix.

Client mới có error/retry thay vì coi workspace thiếu/malformed là empty; write bị chặn cho đến server hydration. Thử lại kết nối giữ nguyên dữ liệu trên thiết bị. Queue retry quá ngưỡng được giữ lại để điều tra, không tự xóa.

## Backup/restore và phát hành

- Operator xác minh backup/PITR thực tế trên Firebase/GCP và quyền restore trước release. Ghi RPO/RTO, thời điểm snapshot, counts và checksum; không chỉ xác nhận nút backup đã bật.
- Restore snapshot vào staging trống; kiểm học viên, kết quả, đề/keys, draft/vocab, finance và media references. Đánh dấu restore drill NOT RUN cho tới khi có bằng chứng.
- Lưu deployment identifier, version manifest, rollback code và schema compatibility. Không rollback security bằng cách mở rộng rules hoặc tắt auth.
- Secrets Admin/AI phải ở server env. `EXAM_MANAGER_EMAILS`/`TEACHER_EMAILS` hoặc verified `teacher` claim cấp quyền API; hậu tố email UI không còn đủ cho quyền backend.
- Quota `AI_DAILY_USER_UNITS`/`AI_DAILY_GLOBAL_UNITS` lưu shared Firestore counters. Đây là request units, không phải giới hạn thanh toán USD; vẫn cần cloud billing alerts và provider budgets. Quota service lỗi thì paid operations trả 503, không fallback về unlimited.

## Alerts cần cấu hình bên ngoài repo

Theo dõi error rate/401/403/429/503, count delta đột ngột về zero, Firestore writes, queue/job failures và AI/billing usage. Counter chỉ lưu UID hash/day/units, không lưu prompts/PII. Đặt owner, threshold và đường xử lý theo lưu lượng lớp học thật; thử alert trên staging trước khi bật paging. Việc thêm runbook không chứng minh các alert đã hoạt động.

## Phạm vi chưa được xác minh

Vercel production đã báo Ready cho commit ứng dụng `e7e508e` ngày 2026-11-29; smoke test `/` và `/api/health` trả 200. Chưa đổi rules active, chưa chạy migration, chưa restore cloud, chưa kiểm profile Edge của người dùng. Chưa có staging theo xác nhận của chủ dự án. Không chạy cleanup cron hoặc provider trả phí để kiểm các bước trên.
