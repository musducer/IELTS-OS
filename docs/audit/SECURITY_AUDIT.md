# Security audit

Xem mức độ, 16 thuộc tính từng finding tại [master report](AUDIT_REPORT.md). Evidence là code local, deployed configuration chưa xác minh.

## Threat model

| STRIDE | Actor/asset/boundary | Abuse và finding |
|---|---|---|
| Spoofing | Bot → API; frontend Origin/Bearer → server | AUTH-01, không tin Origin hay UID client |
| Tampering | Student → Firestore shared doc, coin/score/draft | SEC-02; DATA-01 stale teacher writes |
| Repudiation | Client ledger/log có thể sửa; API rate state in RAM | SEC-02, AI-01; log client không phải audit trail tin cậy |
| Information disclosure | Student/compromised account → PII, finance, answer key | SEC-01; teacher khác cùng workspace không có tenant boundary |
| Denial of service | Bot/upload malform → parser/provider/Storage | AUTH-01, AI-01; giới hạn ZIP là mitigation, không phải quota |
| Elevation | Role UI/domain suffix → quyền giáo viên | Domain policy tĩnh, chưa custom claims/class membership; cần kiểm quy trình cấp tài khoản |

Assets gồm hồ sơ học viên, bài làm, đề/đáp án, tài chính, secrets server và ngân sách AI. Attackers: bot không đăng nhập, student ác ý, account bị chiếm, teacher vượt lớp, file độc hại, dependency bị thay. Trust boundaries: browser→Auth; SDK→rules; browser→API; Admin→Firestore/Storage (bypass client rules); API→provider/media hosts; upload→parser/LLM; service worker→app version.

## Firestore authorization matrix (rules trong repo)

R = get/list; C/U/D = create/update/delete. Không có field-level read filtering.

| Path | Anonymous | Student | Teacher domain | Backend Admin |
|---|---|---|---|---|
| workspace root | deny | R; U mọi field ngoài blacklist, không C/D | R/C/U, D deny | IAM/Admin |
| quizzes | deny | R mọi đề và keys | R/C/U/D | IAM/Admin |
| writingDrafts | deny | R/C/U/D mọi owner | R/C/U/D | IAM/Admin |
| audioUploads, examBulkOperations | deny | deny | R/C/U/D | IAM/Admin |
| live_arena | deny | R/C/U/D | R/C/U/D | IAM/Admin |
| ielts_vocab/*/cards/* | deny | R/C/U/D mọi owner | R/C/U/D | IAM/Admin |
| generation batches/jobs/media/slots và unmatched | deny | deny | deny qua SDK | IAM/Admin |

Workspace blacklist bảo vệ transactions/history/schedules/... nhưng không students/results/coins. Default-deny unmatched là lớp tốt; không chữa permissive explicit matches. Không có UID ownership, schema allow-list, immutable owner hoặc teacher-class membership. Test emulator NOT RUN, không suy diễn rules đã deploy.

## Authentication và privileged operations

Firebase email/password, SDK persistence mặc định; role suffix @ielts.os không phải custom claims. General guard có lỗ AUTH-01. `_require_exam_manager` verify token check_revoked=True, cho domain hoặc email allow-list; general guard verify check_revoked=False. Token revocation cho general route có độ trễ tùy token lifetime, chưa kiểm live. Manager routes đọc/download/retry/reprocess batch bằng ID không đều check actor ownership; nếu mọi teacher là cùng admin group có thể đúng policy, nếu tách teacher/tenant thì cần BOLA test trước khi xác nhận vulnerability.

## API inventory — 34 route declarations

G là `_verify_api_request_guard`: rate theo bucket/IP/process và origin; **không phải auth bắt buộc** (AUTH-01). M là `_require_exam_manager`: Admin token + role/domain/allow-list; không có rate-limit chung tự động. Các guard strings dưới đây giữ call-site options/rate. `API_ROUTE` hiện dùng GET/HEAD cho audio. Purpose/data theo handler; input constraints là những gì đã thấy, không phải cam kết schema đầy đủ.

| Method/path | Handler/source | Purpose/data | Authentication/authorization/rate | Input/size validation | Paid resource |
|---|---|---|---|---|---|
| `POST /api/upload_docx` | [upload_docx](../../api/index.py#L2385) | DOCX parse | `_verify_api_request_guard(request, teacher_only=True, rate_bucket='upload_docx', max_per_minute=30)` | DOCX bounded read + ZIP gate | Storage/Firestore/fetch cost |
| `POST /api/upload_docx_batch` | [upload_docx_batch](../../api/index.py#L2408) | DOCX parse | `_verify_api_request_guard(request, teacher_only=True, rate_bucket='upload_docx_batch', max_per_minute=20)` | DOCX bounded read + ZIP gate | Storage/Firestore/fetch cost |
| `POST /api/upload_docx_supplement` | [upload_docx_supplement](../../api/index.py#L2453) | DOCX parse | `_verify_api_request_guard(request, teacher_only=True, rate_bucket='upload_docx_supplement', max_per_minute=30)` | DOCX bounded read + ZIP gate | Storage/Firestore/fetch cost |
| `POST /api/scan_exam_page` | [scan_exam_page](../../api/index.py#L2517) | AI/source content | `_verify_api_request_guard(request, teacher_only=True, rate_bucket='scan_exam_page', max_per_minute=20)` | path/query validation; see source | Có/khả năng gọi provider |
| `POST /api/exam-generation/batches/direct` | [create_direct_exam_generation_batch](../../api/index.py#L3100) | durable batch/job | `_require_exam_manager(request)` | metadata/ticket + object verification | Storage/Firestore/fetch cost |
| `POST /api/exam-generation/batches/{batch_id}/finalize-upload` | [finalize_direct_exam_generation_batch](../../api/index.py#L3248) | durable batch/job | `_require_exam_manager(request)` | metadata/ticket + object verification | Storage/Firestore/fetch cost |
| `POST /api/exam-generation/batches` | [create_exam_generation_batch](../../api/index.py#L3332) | durable batch/job | `_require_exam_manager(request)` | DOCX bounded read + ZIP gate | Storage/Firestore/fetch cost |
| `POST /api/exam-generation/batches/{batch_id}/advance` | [advance_exam_generation_batch](../../api/index.py#L3424) | durable batch/job | `_require_exam_manager(request)` | path/query validation; see source | Có/khả năng gọi provider |
| `POST /api/exam-generation/batches/{batch_id}/retry` | [retry_exam_generation_batch](../../api/index.py#L3456) | durable batch/job | `_require_exam_manager(request)` | path/query validation; see source | Storage/Firestore/fetch cost |
| `GET /api/exam-generation/batches/{batch_id}` | [get_exam_generation_batch](../../api/index.py#L3480) | durable batch/job | `_require_exam_manager(request)` | path/query validation; see source | Storage/Firestore/fetch cost |
| `POST /api/exam-generation/batches/{batch_id}/reprocess` | [reprocess_exam_generation_batch](../../api/index.py#L3495) | durable batch/job | `_require_exam_manager(request)` | path/query validation; see source | Storage/Firestore/fetch cost |
| `GET /api/exam-generation/jobs/{job_id}/docx` | [download_exam_generation_docx](../../api/index.py#L3510) | durable batch/job | `_require_exam_manager(request)` | path/query validation; see source | Storage/Firestore/fetch cost |
| `POST /api/exam-audio/uploads` | [create_exam_audio_upload](../../api/index.py#L3732) | audio Storage | `_require_exam_manager(request)` | metadata/ticket + object verification | Storage/Firestore/fetch cost |
| `POST /api/exam-audio/uploads/{upload_id}/complete` | [complete_exam_audio_upload](../../api/index.py#L3802) | audio Storage | `_require_exam_manager(request)` | metadata/ticket + object verification | Storage/Firestore/fetch cost |
| `API_ROUTE /api/audio/{audio_key}/{filename}` | [hosted_audio](../../api/index.py#L3868) | audio Storage | `public` | path/query validation; see source | Storage/Firestore/fetch cost |
| `API_ROUTE /api/audio/{audio_key}` | [hosted_audio_short](../../api/index.py#L3923) | audio Storage | `public` | path/query validation; see source | Storage/Firestore/fetch cost |
| `POST /api/ai_critique` | [ai_critique](../../api/index.py#L5106) | AI/source content | `_verify_api_request_guard(request, teacher_only=False, rate_bucket='ai_critique', max_per_minute=45)` | payload/body; endpoint-specific checks, no common total body cap | Có/khả năng gọi provider |
| `POST /api/writing/critique` | [ai_critique](../../api/index.py#L5106) | AI/source content | `_verify_api_request_guard(request, teacher_only=False, rate_bucket='ai_critique', max_per_minute=45)` | payload/body; endpoint-specific checks, no common total body cap | Có/khả năng gọi provider |
| `POST /api/writing_critique` | [ai_critique](../../api/index.py#L5106) | AI/source content | `_verify_api_request_guard(request, teacher_only=False, rate_bucket='ai_critique', max_per_minute=45)` | payload/body; endpoint-specific checks, no common total body cap | Có/khả năng gọi provider |
| `POST /api/ai_feedback` | [ai_feedback](../../api/index.py#L5113) | AI/source content | `_verify_api_request_guard(request, teacher_only=False, rate_bucket='ai_feedback', max_per_minute=30)` | payload/body; endpoint-specific checks, no common total body cap | Có/khả năng gọi provider |
| `POST /api/ai_explain` | [ai_explain](../../api/index.py#L5524) | AI/source content | `_verify_api_request_guard(request, teacher_only=False, rate_bucket='ai_explain', max_per_minute=45)` | payload/body; endpoint-specific checks, no common total body cap | Có/khả năng gọi provider |
| `POST /api/analyze_error_dna` | [analyze_error_dna](../../api/index.py#L6094) | AI/source content | `_verify_api_request_guard(request, teacher_only=False, rate_bucket='analyze_error_dna', max_per_minute=20)` | payload/body; endpoint-specific checks, no common total body cap | Có/khả năng gọi provider |
| `POST /api/review_copilot` | [review_copilot](../../api/index.py#L6224) | AI/source content | `_verify_api_request_guard(request, teacher_only=False, rate_bucket='review_copilot', max_per_minute=40)` | payload/body; endpoint-specific checks, no common total body cap | Có/khả năng gọi provider |
| `POST /api/ai_review_chat` | [ai_review_chat](../../api/index.py#L6328) | AI/source content | `_verify_api_request_guard(request, teacher_only=False, rate_bucket='ai_review_chat', max_per_minute=40)` | payload/body; endpoint-specific checks, no common total body cap | Có/khả năng gọi provider |
| `POST /api/writing_sandbox_coach` | [writing_sandbox_coach](../../api/index.py#L6391) | AI/source content | `_verify_api_request_guard(request, teacher_only=False, rate_bucket='writing_sandbox_coach', max_per_minute=30)` | payload/body; endpoint-specific checks, no common total body cap | Có/khả năng gọi provider |
| `POST /api/ai_vocab` | [ai_vocab](../../api/index.py#L7128) | AI/source content | `_verify_api_request_guard(request, teacher_only=False, rate_bucket='ai_vocab', max_per_minute=25)` | payload/body; endpoint-specific checks, no common total body cap | Có/khả năng gọi provider |
| `POST /api/ai_transcribe` | [ai_transcribe](../../api/index.py#L8547) | AI/source content | `_require_exam_manager(request)` | payload/body; endpoint-specific checks, no common total body cap | Có/khả năng gọi provider |
| `GET /api/exam-media/{asset_id}` | [hosted_exam_media](../../api/index.py#L8561) | media fetch | `public` | path/query validation; see source | Storage/Firestore/fetch cost |
| `GET /api/exam-generation/media/{media_key:path}` | [hosted_exam_generation_media](../../api/index.py#L8585) | durable batch/job | `public` | path/query validation; see source | Storage/Firestore/fetch cost |
| `GET /api/image_base64` | [proxy_image_to_base64](../../api/index.py#L8594) | media fetch | `_verify_api_request_guard(request, teacher_only=False, rate_bucket='image_base64', max_per_minute=60)` | payload/body; endpoint-specific checks, no common total body cap | Storage/Firestore/fetch cost |
| `POST /api/exams/bulk/mode` | [bulk_exam_mode](../../api/index.py#L8675) | workspace/admin | `_require_exam_manager(request)` | payload/body; endpoint-specific checks, no common total body cap | Storage/Firestore/fetch cost |
| `POST /api/exams/bulk/publish` | [bulk_exam_publish](../../api/index.py#L8697) | workspace/admin | `_require_exam_manager(request)` | payload/body; endpoint-specific checks, no common total body cap | Storage/Firestore/fetch cost |
| `GET /api/maintenance/cleanup_attempts` | [cleanup_expired_attempts](../../api/index.py#L8720) | workspace/admin | `CRON_SECRET Bearer` | payload/body; endpoint-specific checks, no common total body cap | Storage/Firestore/fetch cost |
| `GET /api/health` | [health_check](../../api/index.py#L8767) | health | `public` | path/query validation; see source | Không AI |

General failure: guard trả HTTP 401/403/429, parser 400/413/415 hoặc success:false; generation 404/409/503 và retry states; AI có thể trả HTTP 200 với success:false/provider code; global exception handler JSON 500. Không coi HTTP 200 là AI success. Các endpoint synchronous parser/provider trong async route cần load/timeout profiling; chưa stress-test. Health không xác minh dependencies. Manager routes cần kiểm actor binding và idempotency theo endpoint, không chỉ role.

## Storage, file và SSRF

Audio `get` public, `list` deny; teacher toàn domain có write/delete với MIME audio và size 512 MiB. Signed ticket flow kiểm file signature/owner/path/expiry trong complete; Admin upload khác với client rule. Generated media endpoint public theo content-addressed ID, immutable public CDN; phù hợp public diagrams nhưng không phải private student attachment boundary. Cần quyết định phân loại nội dung trước khi dùng cho hồ sơ riêng.

DOCX chuẩn đọc tối đa MAX_DOCX_UPLOAD_BYTES+1, check extension/MIME/ZIP members/uncompressed totals/encryption/required entries trước python-docx; raw pipeline riêng 20 MiB/60 MiB/2500 entries. Không thấy `extractall` vào user path ở đường đã trace. Không khẳng định chống mọi XML/entity/CPU attack; cần synthetic malicious corpus và load/memory test. Multipart parser nhận request trước handler cap nên cần proxy/body limit nữa.

SSRF helper chặn scheme/credential/private IP, resolve và kiểm redirect; typo API-01 làm hostname fetch lỗi. Không pin resolved IP vào socket kết nối: DNS rebinding là gap cần test, chưa report exploit confirmed. Không gọi metadata/private hosts trong audit.

## XSS/HTML, headers và secrets

`sanitizeRichHtml` dùng DOMPurify, nhiều renderer gọi renderSafeHTML; `StaticHtmlBlock` tự nhận raw HTML nên correctness phụ thuộc caller. Writing prompt sanitize và nhiều PDF fields escape. Chưa có end-to-end payload proof, không báo confirmed XSS. Kiểm đủ SVG, event handlers, URL protocols, imported DOCX và AI output trước sửa sanitizer.

Vercel khai X-Content-Type-Options, X-Frame-Options, Referrer-Policy, Permissions-Policy; không thấy CSP/HSTS khai trong repo. HSTS có thể được hosting cấp: live header NOT VERIFIED. Nên đo/chạy CSP report-only trước enforce vì app có inline style/font/media. Firebase browser config là public app identifier, không gọi nó là privileged secret. Service account/provider keys đọc server env; không in giá trị. Chưa quét toàn Git history hay xác minh secret bên ngoài repo.

## AI và privacy

Prompts raw pipeline đóng SOURCE_DATA boundaries, schema/grounding/critic/round-trip fail-closed là mitigation; không bảo đảm mọi indirect prompt injection bị loại. Provider calls gửi essay/passage/transcript/question và context; consent/retention/provider account policies chưa xác minh. Không thấy model-generated code được exec trong pipeline đã trace. Bounded retries/workers/repair và durable leases có tests; limiter/quota toàn hệ thống chưa có (AI-01).

## Dependencies/supply chain

`package-lock.json` có; root requirements không pin, api requirements pin một số package cũ và metadata Python khác Docker; không thấy Python production lock được áp dụng trong Docker. Docker base python:3.11-slim không pin digest; không thấy CI workflow/security gate. Không thực hiện forced upgrade. Xem bảng scan trong master; nếu npm registry không truy cập được thì không có kết luận CVE mới. pip-audit/Bandit/Semgrep/Gitleaks/Trivy chưa chạy nếu không có executable; cần bổ sung CI riêng sau audit.

DEP-01 được đối chiếu trực tiếp nguồn maintainer ngày audit: python-multipart 0.0.6 nằm trong dải affected của [Content-Type Header ReDoS](https://github.com/Kludex/python-multipart/security/advisories/GHSA-2jv5-9r88-3w3p) (<=0.0.6, patched 0.0.7) và [multipart boundary DoS](https://github.com/Kludex/python-multipart/security/advisories/GHSA-59g5-xgcq-4qw3) (<0.0.18). Đây là version/range verification, không phải chạy exploit. Advisory mới [unbounded part headers](https://github.com/Kludex/python-multipart/security/advisories/GHSA-pp6c-gr5w-3c5g) cũng cần kiểm khi chọn target upgrade; audit không chỉ định version upgrade tự động. Starlette local 0.27.0, FastAPI 0.104.1; production versions chưa biết.

Bandit đã chạy trên api/exam_generator: 50 flags (13 MEDIUM, 37 LOW, 0 HIGH); URL open/XML/subprocess/exception-pass cần manual triage. B105 tại placeholder/reset token là heuristic, chưa thấy privileged credential value; B310 không tự chứng minh SSRF vì có helper validation; B314 cần corpus XML để đánh giá; không thêm false positive vào severity counts. pip-audit và npm audit bị chặn network. Firebase CLI có nhưng Java không thấy trên PATH, emulator chưa cấu hình; rules tests NOT RUN. Semgrep/Gitleaks/Trivy không thấy executable.
