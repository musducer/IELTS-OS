# IELTS OS — Audit report

Báo cáo này là baseline trước remediation (source HEAD `6de4356`). Source/line references phản ánh thời điểm audit. Xem [REMEDIATION_STATUS.md](REMEDIATION_STATUS.md) cho trạng thái sau các thay đổi local; không đọc severity baseline như bằng chứng mọi lỗi vẫn chưa được sửa hoặc production đã được vá.


Ngày audit: 2026-11-27 (Asia/Saigon). Checkout local; README/CHANGELOG đang có thay đổi từ nhiệm vụ trước và được giữ nguyên. Không deploy, không truy cập Firestore production, không chạy AI trả phí, không thay application logic/rules/dependency.

## Executive summary

Rủi ro **CRITICAL nếu rules/source hiện tại được dùng trên production**. Hai vấn đề quyền Firestore cho phép đọc dữ liệu nhạy cảm/đáp án và sửa dữ liệu người khác; một đường merge teacher có thể ghi danh sách mất bản ghi server. Guard general API có compatibility bypass được tái hiện local. Đây là đánh giá code/isolated execution, không phải chứng nhận hệ thống đã bị khai thác.

Phân bố findings có bằng chứng code/tái hiện: {'P0': 3, 'P1': 5, 'P2': 5, 'P3': 1}; thêm OPS-01 chưa xác minh hạ tầng. **CONFIRMED-production: 0**; REPRODUCED chỉ nghĩa tái hiện local, CODE-VERIFIED là source đã xác minh. Severity không tự hạ chỉ vì chưa có quyền truy cập live, nhưng điều kiện deployed rules được nêu riêng.

Edge normal/InPrivate: **chưa xác nhận root cause**. Có các đường lỗi hydration/auth/storage phù hợp với sự khác nhau giữa profile; không thể dùng hiện tượng InPrivate hoạt động để kết luận dữ liệu đã mất hay chưa mất. Xem [incident](INCIDENT_EDGE_ZERO_DATA.md).

## Scope và phương pháp

Đọc README, AGENTS, handoff, changelog, backlog security, playbook/parser conventions; đối chiếu template/generated source/split, API/durable jobs, exam_generator, Firebase rules/init, PWA, manifests/dependencies, Docker/Vercel và tests. Static tracing tập trung trust boundary và state/write path; AST inventory toàn bộ route API; test mocks/synthetic, compiler trong scratch. Không tuyên bố manual trace đầy đủ mọi dòng hay mọi question-type/browser combination.

Kiến trúc: browser Firebase Auth → SDK trực tiếp Firestore/Storage; React state/localStorage/IndexedDB → snapshot/transaction/journal; FastAPI cho AI, DOCX, audio ticket/proxy và durable jobs; jobs checkpoint Firestore/Storage; Vercel static/Function, Cloud Run script là tùy chọn chưa xác minh live. Browser scoring/filters không phải boundary bảo mật.

## Findings theo severity

| ID | Severity | Evidence | Finding |
|---|---|---|---|
| SEC-01 | P0 | CODE-VERIFIED | Workspace và answer keys đọc được bởi mọi tài khoản đăng nhập |
| SEC-02 | P0 | CODE-VERIFIED | Student có thể sửa dữ liệu học viên/kết quả và xóa draft/vocab của người khác |
| DATA-01 | P0 | REPRODUCED | Teacher student merge loại bỏ bản ghi server không có trong payload cũ/rỗng |
| AUTH-01 | P1 | REPRODUCED | Guard teacher_only có nhánh cho phép không có danh tính |
| SYNC-01 | P1 | CODE-VERIFIED | Cache snapshot có thể kết thúc loading; listener không có error callback |
| AUTH-02 | P1 | CODE-VERIFIED | State và async work không được reset/ràng buộc epoch khi đổi tài khoản |
| REL-01 | P2 | CODE-VERIFIED | Storage exception có thể ngắt auth callback trước khi kết thúc authChecking |
| DATA-02 | P2 | CODE-VERIFIED | Journal hết hạn/retry bị lọc rồi xóa; bounded tombstones/ledger mất tính vĩnh viễn |
| API-01 | P2 | REPRODUCED | External hostname validation dùng biến sockevt chưa định nghĩa |
| AI-01 | P1 | CODE-VERIFIED | Quotas/rate-limit chỉ theo process/IP, chưa có ngân sách UID/global bền vững |
| OPS-01 | P2 | NOT VERIFIED | Chưa có bằng chứng backup/restore và giám sát thay đổi dataset được kiểm thử |
| ARCH-01 | P3 | CODE-VERIFIED | Shared monolith và schema tách rời làm tăng rủi ro regression/khó kiểm quyền |
| TEST-01 | P2 | REPRODUCED | Pipeline regression chưa xanh; provider tests có nhánh thoát mock ra network |
| PERF-01 | P2 | REPRODUCED | Main JS chunk lớn, ảnh hưởng tải/parse trên thiết bị yếu |
| DEP-01 | P1 | CODE-VERIFIED | Upload stack pin python-multipart 0.0.6 có advisory DoS được maintainer xác nhận |

### SEC-01 — Workspace và answer keys đọc được bởi mọi tài khoản đăng nhập

- Severity: **P0**. Evidence: **CODE-VERIFIED**. Confidence: cao về code path; chưa xác minh production.
- Files/functions: [firestore.rules:16](../../firestore.rules#L16), [src/App.template.tsx:94](../../src/App.template.tsx#L94), [src/App.template.tsx:2031](../../src/App.template.tsx#L2031).
- Root cause: Rules cho phép read/get/list workspace và quizzes không có ownership, lớp, publish hay attempt gate. Workspace chứa PII, học phí/giao dịch, kết quả; Quiz chứa correctAnswer. Frontend mới lọc/redact sau khi tải, không bảo vệ network response.
- Preconditions: User có Firebase account; deployed rules phải trùng repository (chưa xác minh live).
- Safe reproduction: Emulator: seed teacher A, students A/B, quiz draft có key; dùng student A thử get/list workspace/quizzes. Không dùng dữ liệu thật.
- Impact: Lộ dữ liệu học viên, thông tin tài chính và đáp án trước thi; không có tenant boundary cho giáo viên.
- Remediation: Tách dữ liệu theo UID/class và read model dành cho học viên; giữ đáp án/đề chưa cấp quyền ở server. Migrate/test song song trước khi siết rules.
- Regression risks: Siết rules ngay trên shared document có thể làm ngừng toàn bộ student sync.
- Required tests: REG-01, REG-02, REG-03. Complexity: Lớn. Dependencies: Không bắt buộc.
### SEC-02 — Student có thể sửa dữ liệu học viên/kết quả và xóa draft/vocab của người khác

- Severity: **P0**. Evidence: **CODE-VERIFIED**. Confidence: cao về code path; chưa xác minh production.
- Files/functions: [firestore.rules:19](../../firestore.rules#L19), [firestore.rules:43](../../firestore.rules#L43), [firestore.rules:60](../../firestore.rules#L60).
- Root cause: Workspace update chỉ cấm một blacklist field; students, quizResults, coinTransactions, rewardCodes, giftCatalog không nằm trong đó. Draft/vocab/live_arena cho mọi authenticated user read/write, không check UID/schema/immutable owner.
- Preconditions: Student token và rules repo được triển khai; không cần sửa UI.
- Safe reproduction: Emulator seed 2 users: student A update students/quizResults, delete draft/card của B; teacher-only transactions update phải bị deny (control).
- Impact: Có thể xóa hàng loạt thông tin học viên, giả điểm/coins/rewards, sửa bài người khác. Client-side scoring và merge không chống request trực tiếp.
- Remediation: Server-authoritative grading/coin operations; per-owner documents, deny-by-default allow-list field và immutable ownership. Không tin amount/studentId do client gửi.
- Regression risks: Phải chuyển các luồng autosave/reward hợp lệ cùng schema migration.
- Required tests: REG-01, REG-03, REG-12. Complexity: Lớn. Dependencies: SEC-01.
### DATA-01 — Teacher student merge loại bỏ bản ghi server không có trong payload cũ/rỗng

- Severity: **P0**. Evidence: **REPRODUCED**. Confidence: cao về code path; chưa xác minh production.
- Files/functions: [src/App.template.tsx:7803](../../src/App.template.tsx#L7803), [src/App.template.tsx:7581](../../src/App.template.tsx#L7581), [src/App.template.tsx:12263](../../src/App.template.tsx#L12263).
- Root cause: Trong teacher branch key students, finalUpdate được tạo bằng localVal.map thay vì giữ server-only IDs. Transaction đọc server mới nhất nhưng vẫn ghi mảng bị cắt. syncData/performSyncData không có hydration/UID-epoch gate.
- Preconditions: Teacher gửi students rỗng hoặc danh sách cũ thiếu bản ghi. Không khẳng định startup tự gửi [] hoặc đây là nguyên nhân incident Edge.
- Safe reproduction: Đã thực thi assignment trích nguyên từ source trong Node: server [a,b], local [] → []; local [a] → [a]. Bước emulator tiếp: stub transaction/document rồi assert students server không bị mất.
- Impact: Đường ghi có khả năng xóa dữ liệu hợp lệ; một teacher tab cũ có thể làm mất học viên thêm từ thiết bị khác. Không có production write nào trong audit.
- Remediation: Dùng CRUD theo ID/revision; server-only records được giữ; xóa chỉ bằng explicit authorized tombstone. Chặn write/replay khi chưa hydrate server và khi auth epoch đổi.
- Regression risks: Union máy móc làm sống lại học viên đã xóa; cần quy ước delete/restore rõ ràng.
- Required tests: REG-04, REG-05, REG-06. Complexity: Vừa. Dependencies: SEC-02.
### AUTH-01 — Guard teacher_only có nhánh cho phép không có danh tính

- Severity: **P1**. Evidence: **REPRODUCED**. Confidence: cao về code path; chưa xác minh production.
- Files/functions: [api/index.py:346](../../api/index.py#L346), [api/index.py:394](../../api/index.py#L394), [api/index.py:297](../../api/index.py#L297).
- Root cause: teacher_only chỉ kiểm trong nhánh token+Admin credentials. Trusted Origin không token vẫn trả uid=session; khi thiếu Admin credentials một Bearer bất kỳ cũng qua. Origin/CORS không phải authentication.
- Preconditions: Endpoint dùng general guard; manager endpoints dùng _require_exam_manager là đường khác, không bị gộp vào kết luận này.
- Safe reproduction: Đã gọi guard với Request giả, teacher_only=True, Origin localhost, không token và mock verify_id_token ném nếu bị gọi: vẫn qua. Bogus Bearer khi credentials trống cũng qua. Không gọi AI.
- Impact: DOCX/OCR và AI general endpoints có thể bị gọi ngoài quyền dự kiến; tạo tải/chi phí.
- Remediation: Fail closed khi cần auth; verify token trước role; origin là lớp bổ sung. Rollout tương thích frontend và smoke-test mọi AI flow.
- Regression risks: WritingFeedback có fetch trực tiếp thiếu auth header; bật gate cần đồng bộ caller.
- Required tests: REG-07, REG-08. Complexity: Vừa. Dependencies: Không bắt buộc.
### SYNC-01 — Cache snapshot có thể kết thúc loading; listener không có error callback

- Severity: **P1**. Evidence: **CODE-VERIFIED**. Confidence: cao về code path; chưa xác minh production.
- Files/functions: [src/App.template.tsx:6641](../../src/App.template.tsx#L6641), [src/App.template.tsx:6593](../../src/App.template.tsx#L6593), [src/App.template.tsx:6779](../../src/App.template.tsx#L6779), [src/App.template.tsx:6820](../../src/App.template.tsx#L6820).
- Root cause: fromCache chỉ bị bỏ qua trong cửa sổ mutation ngắn. clean(missing/non-array) → []; setLoaded(true) kể cả snap.exists=false. Workspace/quizzes/live listeners thiếu error handler. Subscription effect không chờ currentUser/authChecking trước khi đăng ký.
- Preconditions: Cached thiếu field/empty document, permission/network error hoặc auth pending; khả năng khác nhau theo profile.
- Safe reproduction: Chưa tái hiện Edge thật. Synthetic snapshot fromCache:true/data:{} hoặc exists:false vào callback; kiểm loaded/empty và error callback. Quy trình đầy đủ trong incident report.
- Impact: Zero UI không thể phân biệt empty thật với chưa tải/lỗi. Kết hợp DATA-01 có thể tăng rủi ro write từ partial state.
- Remediation: Gating theo resolved auth+server hydration; phân biệt cache-ready/server-ready/empty/error; error callback và safe retry; pending writes phải được bảo toàn.
- Regression risks: Offline học viên cần còn đọc được cache; không khóa phục hồi bài làm.
- Required tests: REG-05, REG-06, REG-09. Complexity: Vừa. Dependencies: DATA-01.
### AUTH-02 — State và async work không được reset/ràng buộc epoch khi đổi tài khoản

- Severity: **P1**. Evidence: **CODE-VERIFIED**. Confidence: cao về code path; chưa xác minh production.
- Files/functions: [src/App.template.tsx:6574](../../src/App.template.tsx#L6574), [src/App.template.tsx:8056](../../src/App.template.tsx#L8056), [src/App.template.tsx:12296](../../src/App.template.tsx#L12296), [src/App.template.tsx:5652](../../src/App.template.tsx#L5652).
- Root cause: Auth callback đổi currentUser/role nhưng không reset loaded và shared state; logout chỉ xóa device session rồi signOut. Sync chain/ref/timer không có captured UID epoch. Một số key (exam draft/folders/package tombstones) dùng chung origin; nhiều key theo email, không project+UID+schema.
- Preconditions: A→B cùng profile hoặc nhiều tab; pending operations đang chạy. Chưa tái hiện cross-account write.
- Safe reproduction: Local/emulator: A có pending write và state, sign out→B, trì hoãn snapshot/transaction; assert B không thấy/replay A.
- Impact: Hiển thị dữ liệu tài khoản trước, replay trong auth context mới; global tombstone có thể giấu package ở account khác.
- Remediation: Reset account state/ready refs theo epoch, hủy/đóng băng queue cũ; keys project+UID+schema và migration giữ journals cũ để phục hồi có kiểm soát.
- Regression risks: Xóa key tùy tiện gây mất draft chưa sync.
- Required tests: REG-06, REG-10. Complexity: Vừa. Dependencies: SYNC-01.
### REL-01 — Storage exception có thể ngắt auth callback trước khi kết thúc authChecking

- Severity: **P2**. Evidence: **CODE-VERIFIED**. Confidence: cao về code path; chưa xác minh production.
- Files/functions: [src/App.template.tsx:6579](../../src/App.template.tsx#L6579), [src/App.template.tsx:6582](../../src/App.template.tsx#L6582), [src/App.template.tsx:5814](../../src/App.template.tsx#L5814).
- Root cause: setItem trong auth callback đứng trước setAuthChecking(false) và không try/catch; nhiều storage reads/session claims không được guard.
- Preconditions: Edge profile có storage restriction/quota/error; chưa xác minh điều kiện này trên profile bị lỗi.
- Safe reproduction: Browser fixture override storage.setItem ném QuotaExceededError/SecurityError tại login; kiểm UI không kẹt và dữ liệu local được giữ.
- Impact: Auth/loading có thể kẹt, effect claim có thể lỗi. Không tự chứng minh hiển thị zero.
- Remediation: Storage adapter có try/catch, auth finalization trong finally, thông báo degraded persistence; không coi exception là dataset rỗng.
- Regression risks: Fallback memory không được hứa đã lưu bền vững.
- Required tests: REG-11. Complexity: Nhỏ. Dependencies: Không bắt buộc.
### DATA-02 — Journal hết hạn/retry bị lọc rồi xóa; bounded tombstones/ledger mất tính vĩnh viễn

- Severity: **P2**. Evidence: **CODE-VERIFIED**. Confidence: cao về code path; chưa xác minh production.
- Files/functions: [src/App.template.tsx:5662](../../src/App.template.tsx#L5662), [src/App.template.tsx:5673](../../src/App.template.tsx#L5673), [src/App.template.tsx:7986](../../src/App.template.tsx#L7986), [src/App.template.tsx:5700](../../src/App.template.tsx#L5700).
- Root cause: Pending workspace mutation quá 24h hoặc >=3 retry không còn valid và storage được viết lại/xóa; tombstone/ledger slice giữ số hữu hạn. Không có archive/quarantine trước khi loại.
- Preconditions: Mất mạng lâu, lỗi lặp lại, hoặc lịch sử đủ lớn; replay operation cũ sau khi ledger bị đẩy ra có thể áp lại.
- Safe reproduction: Fixture journal >24h/3 retry vẫn chưa ack; kiểm reader loại nó. Test 2001 ops và stale tombstone ngoài cap. Chưa chạy các boundary tests này.
- Impact: Mất retry intent/không tự phục hồi; có nguy cơ resurrect/double apply theo workload.
- Remediation: Quarantine/recovery UI cho failed intents; durable idempotency documents có retention theo chính sách và evidence; GC tombstones sau watermark/version đồng bộ.
- Regression risks: Giữ vô hạn localStorage cũng gây quota; cần thiết kế retention.
- Required tests: REG-13, REG-14. Complexity: Vừa. Dependencies: AUTH-02.
### API-01 — External hostname validation dùng biến sockevt chưa định nghĩa

- Severity: **P2**. Evidence: **REPRODUCED**. Confidence: cao về code path; chưa xác minh production.
- Files/functions: [api/index.py:457](../../api/index.py#L457).
- Root cause: _validate_safe_external_url gọi sockevt.getaddrinfo thay vì socket; không thấy định nghĩa/import sockevt. except chỉ bắt socket.gaierror.
- Preconditions: Media/transcription/OCR cần hostname HTTP(S); direct public IP và nội bộ Storage là đường khác.
- Safe reproduction: Đã gọi helper với hostname synthetic .test: NameError trước DNS. Hai case audio external cũng FAIL; xem bảng test.
- Impact: Ảnh/proxy/transcription external có thể thất bại; không kết luận là SSRF bypass vì lỗi đang fail trước fetch.
- Remediation: Sửa typo riêng sau audit, thêm resolver/redirect tests; kiểm SSRF DNS rebinding riêng, không bỏ validation để chữa lỗi.
- Regression risks: Khôi phục fetch mở lại bề mặt SSRF; giữ private-IP, redirect, timeout/size guards.
- Required tests: REG-15. Complexity: Nhỏ. Dependencies: Không bắt buộc.
### AI-01 — Quotas/rate-limit chỉ theo process/IP, chưa có ngân sách UID/global bền vững

- Severity: **P1**. Evidence: **CODE-VERIFIED**. Confidence: cao về code path; chưa xác minh production.
- Files/functions: [api/index.py:321](../../api/index.py#L321), [api/index.py:188](../../api/index.py#L188), [api/index.py:358](../../api/index.py#L358), [exam_generator/pipeline.py:56](../../exam_generator/pipeline.py#L56).
- Root cause: Limiter và Vertex daily counter trong RAM, reset theo instance/process/redeploy. General endpoints không có account budget bền vững. x-forwarded-for được dùng trực tiếp; khả năng spoof phụ thuộc proxy triển khai.
- Preconditions: AI credentials được bật, nhiều instance hoặc request song song; AUTH-01 làm giảm rào cản.
- Safe reproduction: Mock provider counter, 2 worker/process độc lập, nhiều account, restart; không gọi provider trả phí.
- Impact: Chi phí AI/tải DOCX không bị chặn bởi một cap toàn hệ thống đáng tin cậy.
- Remediation: Atomic quota theo UID/tenant/provider và budget chung; idempotency/cancel, bounded cost theo tác vụ; cloud budget alert là lớp vận hành bổ sung.
- Regression risks: Giới hạn quá thấp chặn cả lớp học; giữ bounded job concurrency hiện có.
- Required tests: REG-08, REG-16. Complexity: Vừa. Dependencies: AUTH-01.
### OPS-01 — Chưa có bằng chứng backup/restore và giám sát thay đổi dataset được kiểm thử

- Severity: **P2**. Evidence: **NOT VERIFIED**. Confidence: chưa xác minh cloud, thấp về trạng thái triển khai.
- Files/functions: [api/index.py:8720](../../api/index.py#L8720), [vercel.json:10](../../vercel.json#L10), [src/App.template.tsx:7567](../../src/App.template.tsx#L7567).
- Root cause: Repo có journals/cache và cleanup 30 ngày, không tìm thấy restore drill/backup policy/alert empty dataset. Cloud Console có thể có cấu hình ngoài repo: chưa truy cập.
- Preconditions: Sự cố xóa dữ liệu, shared document overwrite hoặc retention chạy sai.
- Safe reproduction: Yêu cầu operator cung cấp metadata backup và restore drill trên staging; không chạy cleanup/migration trên production.
- Impact: RTO/RPO và khả năng cứu dữ liệu chưa biết; local cache không phải backup server.
- Remediation: Xác minh/export policy, PITR theo khả năng hạ tầng, staging restore drill, alert count delta/write volume/AI spend/auth failures và rollback runbook.
- Regression risks: Backup cũng chứa PII; cần retention/quyền truy cập phù hợp.
- Required tests: REG-17. Complexity: Vừa. Dependencies: Không bắt buộc.
### ARCH-01 — Shared monolith và schema tách rời làm tăng rủi ro regression/khó kiểm quyền

- Severity: **P3**. Evidence: **CODE-VERIFIED**. Confidence: cao về code path; chưa xác minh production.
- Files/functions: [compile_app.py:15](../../compile_app.py#L15), [src/App.template.tsx:1595](../../src/App.template.tsx#L1595), [api/index.py:132](../../api/index.py#L132), [tsconfig.app.json:21](../../tsconfig.app.json#L21).
- Root cause: Template/split chung scope, API monolith, nhiều any, frontend/backend schema độc lập; generated file chỉ ráp chuỗi. Test helper/source assertions không thay thế integration.
- Preconditions: Thay đổi parser/state/UI chung hoặc agent sửa nhầm generated file.
- Safe reproduction: Đối chiếu output compiler trong scratch, typecheck/lint và matrix module; không cần rewrite toàn app.
- Impact: Lỗi có thể lan nhiều module, thiếu compile-time ownership/contracts.
- Remediation: Tách dần auth/storage/sync repository và shared validated contracts, mỗi bước có regression; giữ generator đến khi thay thế được kiểm chứng.
- Regression risks: Refactor rộng cùng migration quyền làm khó rollback.
- Required tests: REG-18. Complexity: Lớn. Dependencies: SEC-01, DATA-01.
### TEST-01 — Pipeline regression chưa xanh; provider tests có nhánh thoát mock ra network

- Severity: **P2**. Evidence: **REPRODUCED**. Confidence: cao về code path; chưa xác minh production.
- Files/functions: [tests/test_exam_generator_pipeline.py:200](../../tests/test_exam_generator_pipeline.py#L200), [tests/test_exam_generator_provider_router.py:137](../../tests/test_exam_generator_provider_router.py#L137).
- Root cause: Chạy local: pipeline 7 failures/21 tests (MANUAL_REVIEW khác contract kỳ vọng); provider-router 3 failures/10, attempted HTTP với key giả thay vì mock, bị network sandbox chặn. Không gộp thành bug provider production khi chưa phân loại fixture/implementation.
- Preconditions: Môi trường hiện tại, provider credentials process bị xóa và Vertex tắt; tests có synthetic key riêng.
- Safe reproduction: unittest discover từng file test_exam_generator_pipeline.py/test_exam_generator_provider_router.py; logs lưu trong audit workspace.
- Impact: Chưa có release gate tin cậy cho raw DOCX; test có thể phụ thuộc transport ngoài ý muốn. IR suite còn BLOCKED thiếu Pillow.
- Remediation: Inject transport/mock mọi provider và chặn network trong unit runner; phân loại/fix contract regression trước release, pin test dependencies riêng.
- Regression risks: Không sửa expectation chỉ để xanh; giữ fail-closed khi fixture thiếu evidence.
- Required tests: REG-16, REG-18. Complexity: Vừa. Dependencies: Không bắt buộc.
### PERF-01 — Main JS chunk lớn, ảnh hưởng tải/parse trên thiết bị yếu

- Severity: **P2**. Evidence: **REPRODUCED**. Confidence: cao về code path; chưa xác minh production.
- Files/functions: [src/main.tsx:3](../../src/main.tsx#L3), [src/App.template.tsx:28](../../src/App.template.tsx#L28).
- Root cause: Scratch Vite production build đo main index 2,074.45 kB, gzip 565.41 kB; exceljs 929.89 kB, html2pdf 935.87 kB, three 531.09 kB ở chunks riêng. Không cộng mọi chunk thành initial download nếu chưa đo waterfall.
- Preconditions: Số đo build hiện tại; chưa đo Edge/mobile CPU/network thực.
- Safe reproduction: Vite build scratch configLoader runner, publicDir:false, không đổi bundle source.
- Impact: Tăng bytes/parse cost; không có bằng chứng main chunk là nguyên nhân zero-data.
- Remediation: Profile startup và route-critical imports; tách teacher/Writing/review code dần, theo dõi bytes/TTI trước-sau.
- Regression risks: Lazy split có thể ảnh hưởng shared scope/generated app; làm từng bước có tests.
- Required tests: REG-18. Complexity: Vừa. Dependencies: ARCH-01.
### DEP-01 — Upload stack pin python-multipart 0.0.6 có advisory DoS được maintainer xác nhận

- Severity: **P1**. Evidence: **CODE-VERIFIED**. Confidence: cao về code path; chưa xác minh production.
- Files/functions: [api/requirements.txt:2](../../api/requirements.txt#L2), [api/index.py:2386](../../api/index.py#L2386).
- Root cause: Manifest và environment local đều python-multipart 0.0.6. Maintainer GHSA-2jv5-9r88-3w3p ghi affected <=0.0.6; GHSA-59g5-xgcq-4qw3 affected <0.0.18. Endpoint FastAPI nhận multipart, validation/guard trong handler chạy sau framework form parsing.
- Preconditions: Deployment dùng dependency này và chấp nhận form requests; version live chưa xác minh.
- Safe reproduction: So manifest + installed metadata với affected ranges từ advisory chính thức. Không gửi DoS payload hoặc load test production.
- Impact: ReDoS/CPU denial of service ở parser trước giới hạn DOCX trong handler; auth trong handler không loại hết risk.
- Remediation: Upgrade có kiểm thử cả FastAPI/Starlette/multipart tương thích, dùng release hiện hành đã xử lý advisory mới; proxy body/time/concurrency limits và multipart regression. Không xem 0.0.7/0.0.18 là mục tiêu đủ an toàn hiện nay.
- Regression risks: Upgrade đồng loạt không kiểm thử có thể làm hỏng uploads/middleware; không forced audit fix.
- Required tests: REG-16, REG-19. Complexity: Vừa. Dependencies: Không bắt buộc.


## Tests thực thi

| Check | Result | Evidence summary |
|---|---|---|
| `guard_repro` | PASS | exit 0 |
| `data_repro` | PASS | exit 0 |
| `test_ai_pedagogical_features` | PASS | Ran 10 tests in 0.054s |
| `test_allow_option_reuse` | PASS | Ran 5 tests in 0.900s |
| `test_audio_upload_and_transcription` | FAIL | Ran 22 tests in 0.061s; FAILED (failures=2) |
| `test_bulk_firestore_transactions` | PASS | Ran 1 test in 0.001s |
| `test_docx_ir` | BLOCKED | ModuleNotFoundError: No module named 'PIL'; Ran 1 test in 0.000s; FAILED (errors=1); Pillow absent; module import failed before IR assertions |
| `test_durable_worker_lease_heartbeat` | PASS | Ran 3 tests in 0.407s |
| `test_exam_generation_direct_upload` | PASS | Ran 6 tests in 0.362s |
| `test_exam_generation_durable` | PASS | Ran 10 tests in 0.082s |
| `test_exam_generation_preflight` | PASS | Ran 4 tests in 0.197s |
| `test_exam_generator_normalization` | PASS | Ran 8 tests in 0.006s |
| `test_exam_generator_pipeline` | FAIL | Ran 21 tests in 14.412s; FAILED (failures=7) |
| `test_exam_generator_provider_router` | FAIL | Ran 10 tests in 0.076s; FAILED (failures=3); transport thoát mock ra HTTP với synthetic keys, network denied. |
| `test_exam_structure` | PASS | Ran 7 tests in 0.123s |
| `test_flowchart_highlight_sync` | PASS | Ran 3 tests in 0.113s |
| `test_gcp_vertex_integration` | PASS | Ran 7 tests in 0.070s |
| `test_highlight_header_media_resilience` | PASS | Ran 4 tests in 0.006s |
| `test_listening_timestamps` | PASS | Ran 4 tests in 0.003s |
| `test_manual_explanations` | PASS | Ran 17 tests in 0.900s |
| `test_matching_evidence_resolution` | PASS | Ran 5 tests in 0.034s |
| `test_matching_features_grouping` | PASS | Ran 2 tests in 0.128s |
| `test_retention_policy` | PASS | Ran 2 tests in 0.000s |
| `test_vocab_classification` | PASS | Ran 6 tests in 0.004s |
| `test_writing_ai_feedback` | PASS | Ran 10 tests in 0.365s |
| `test_writing_docx_import` | PASS | Ran 7 tests in 1.551s |
| `npm_audit` | BLOCKED | BLOCKED: registry advisory bulk request failed; không có kết quả CVE từ scanner.; Registry unavailable |
| `lint` | BLOCKED | ; Command '['node', 'C:\\Users\\hp\\ielts-timer-pro\\node_modules\\eslint\\bin\\eslint.js', 'src']' timed out after 55 seconds |
| `build_modules` | PASS | exit 0 |
| `generate_scratch` | PASS | exit 0 |
| `typecheck` | PASS | exit 0 |
| `vite_build` | BLOCKED | ; EPERM writing Vite config cache through node_modules junction; retry runner |
| `guard_repro` | PASS | exit 0 |
| `vite_build_runner` | PASS | PASS: main 2,074.45 kB / gzip 565.41 kB; publicDir omitted, configLoader runner. |
| `test_annotation_layers_browser` | PASS | exit 0 |
| `test_answer_drag_browser` | PASS | exit 0 |
| `bandit` | FAIL | Completed, exit 1: 50 heuristic flags, 0 HIGH; không coi 50 flags là 50 confirmed vulnerabilities. |
| `pip_audit` | BLOCKED | BLOCKED: advisory network request denied; không phải clean scan.; Network advisory service access denied |

Python syntax parse: 46 files, không tạo pyc. Tests chạy trong process credentials rỗng, Vertex tắt; provider mocked. Một module FAIL do thiếu dependency được ghi rõ, không đánh đồng với lỗi product. Lint FAIL không tự chứng minh mọi warning là bug. Build scratch loại publicDir để không copy media dung lượng lớn; không xác minh video/static assets hay production deployment.

## Giới hạn và kết luận hành động

Không có production logs, UID/build metadata từ hai phiên Edge, deployed rules, Firebase emulator đã cấu hình hay quyền cloud backup/budget. Không đọc token/credential values, không công bố PII hay private exam. Dependency advisory cần scan thành công và xác minh nguồn; không suy diễn CVE từ tuổi version. XSS sinks có DOMPurify/escape ở nhiều đường, còn cần payload browser toàn bộ; không báo confirmed XSS khi chưa nối đủ source→sink.

Ưu tiên: snapshot/backup và chặn thao tác nguy hiểm một cách có kiểm soát → DATA-01 + quyền SEC-01/02 bằng migration có test → AUTH-01/02 + SYNC-01 → quota/journal/regression → refactor/observability. Chi tiết trong [roadmap](REMEDIATION_ROADMAP.md). Chưa thực hiện bất kỳ remediation nào.

## Tài liệu chi tiết

- [Security và endpoint inventory](SECURITY_AUDIT.md)
- [Data integrity và lifecycle](DATA_INTEGRITY_AUDIT.md)
- [Edge incident](INCIDENT_EDGE_ZERO_DATA.md)
- [Remediation roadmap](REMEDIATION_ROADMAP.md)
- [Regression matrix và module coverage](REGRESSION_TEST_MATRIX.md)

## Tổng kết kiểm chứng và command log

- 24 module unittest được chạy: 20 PASS, 3 FAIL, 1 BLOCKED do thiếu Pillow. Các suite FAIL: audio 2/22 cases; pipeline 7/21; provider-router 3/10. Không đổi assertions để làm xanh.
- Browser Chromium local: annotation PASS (27 theme/range/deletion cases và reload/legacy); native drag PASS trên sentence/headings/flowchart/matching/summary/map và kích thước desktop/narrow. Không tương đương test profile Microsoft Edge.
- TypeScript build PASS; Vite JS/CSS build PASS với runner và publicDir:false. Lượt Vite đầu BLOCKED bởi EPERM cache config ở junction; không coi đó là bug ứng dụng.
- Lint BLOCKED sau timeout 55 giây; không có kết quả sạch. Bandit exit 1 vì 50 heuristic flags (13 medium/37 low), chưa là 50 vulnerabilities. npm/pip advisory scans BLOCKED network; DEP-01 có kiểm advisory maintainer qua web riêng.
- Source/config hash được kiểm lại trước bàn giao; không thay application logic, generated file, security rules hoặc deployment configuration.

Command đã dùng (chạy từ repo trừ bước build scratch; đường interpreter thực tế là `.venv\Scripts\python.exe`):

```powershell
# Lặp từng tên file test thật trong tests/, không import hai browser script trong lượt unittest.
.\.venv\Scripts\python.exe -m unittest discover -s tests -p "test_exam_structure.py"
# Cùng pattern được chạy với từng test_*.py còn lại, kết quả từng file ở bảng trên.
.\.venv\Scripts\python.exe tests/test_annotation_layers_browser.py
.\.venv\Scripts\python.exe tests/test_answer_drag_browser.py
node node_modules/eslint/bin/eslint.js src
npm audit --json --ignore-scripts
bandit -r api exam_generator -f json -o <audit-output>/bandit.json
pip-audit --no-deps --disable-pip -r <audit-output>/installed-requirements.txt -f json
```

`<audit-output>` ở command log chỉ biểu diễn thư mục artifact của phiên audit, không phải biến môi trường ứng dụng. pip-audit dùng danh sách name/version lấy từ environment `.venv`, không gửi secrets; không cài/upgrade dependencies. Build: copy source/config vào scratch, ráp `App.tsx` ở đó, đổi tsBuildInfoFile vào scratch, `node .../typescript/bin/tsc -b`, rồi `build({configLoader:'runner',publicDir:false,cacheDir:'.vite-cache'})` qua Vite JS API. Browser fixtures dùng Vite scratch cổng 5173 và route HTML giả; server đã dừng sau test. Unit provider tests có nhánh thử HTTP với synthetic key, bị sandbox chặn; không dùng credentials production và không có paid request thành công.

Artifact/harness và log đầy đủ được giữ ở thư mục workspace của phiên: `tmp/system-audit/` trong project mirror Codex, bên ngoài repository ứng dụng. Khi chuyển audit sang môi trường khác cần mang theo log hoặc chạy lại bằng synthetic fixtures; báo cáo không cam kết CI đã lưu chúng.
