# Regression test matrix

Automation status nói về coverage hiện tại, không chứng nhận acceptance; execution results ở cuối. Mọi test authorization cần Emulator Suite chưa cấu hình, không chạy live.

| ID | Module | Scenario | Preconditions | Expected | Priority | Automation status | Findings |
|---|---|---|---|---|---|---|---|
| REG-01 | Rules | Student A đọc/sửa/xóa tài nguyên B; anonymous và teacher controls | 2 UID + emulator fixtures | Deny cross-owner; allow authorized fields | P0 | NOT RUN; cần bổ sung regression | SEC-01 SEC-02 |
| REG-02 | Exam keys | Get/list unpublished/full quiz bằng student | quiz+attempt fixture | Không trả answer keys trước authorized review | P0 | NOT RUN; cần bổ sung regression | SEC-01 |
| REG-03 | Score/coin | Client forge studentId/score/delta/redeem | mock API/emulator | Server validate identity và tính kết quả; deny direct writes | P0 | NOT RUN; cần bổ sung regression | SEC-02 |
| REG-04 | Student sync | Server [a,b], stale [a] hoặc [] | teacher fixture | Giữ b; delete chỉ explicit authorized | P0 | Audit synthetic assignment REPRODUCED; chưa transaction/E2E regression | DATA-01 |
| REG-05 | Hydration | Cache missing fields/exists=false + server delay | snapshot mock | Không server-ready; không ghi partial dataset | P0 | NOT RUN; cần bổ sung regression | SYNC-01 DATA-01 |
| REG-06 | Auth/queue | A enqueue rồi logout/B login trước txn resolve | 2 accounts + delayed writes | Không A write bằng context B; reset epoch | P1 | NOT RUN; cần bổ sung regression | AUTH-02 DATA-01 |
| REG-07 | API guard | No token/forged Origin/bogus Bearer/missing Admin | Request + mocks | 401/503 fail closed; teacher role sau verify | P1 | Audit guard reproduction, chưa fail-closed regression | AUTH-01 |
| REG-08 | AI abuse | Nhiều UID/instance/retry/restart | mock provider counter | Atomic cost budget; no paid calls | P1 | NOT RUN; cần bổ sung regression | AUTH-01 AI-01 |
| REG-09 | Edge/network | Permission denied, expired auth, slow/offline/reconnect | test profile + emulator | Error/offline != empty; drafts intact | P1 | NOT RUN; cần bổ sung regression | SYNC-01 |
| REG-10 | Account switch | Normal/InPrivate same UID và project; global keys seeded | Edge staging | Dữ liệu server giống nhau, account isolation | P1 | NOT RUN; cần bổ sung regression | AUTH-02 |
| REG-11 | Storage | QuotaExceededError/SecurityError tại auth/claim | browser fixture | Auth finalizes, warning; preserve journal | P2 | NOT RUN; cần bổ sung regression | REL-01 |
| REG-12 | Exam persistence | All types, sections, reload, submit twice, timer skew | synthetic LRWI test | Answers/notes/gaps/media survive; idempotent server scoring | P1 | Partial existing unit/browser fixtures; gaps remain | SEC-02 |
| REG-13 | Journals | 24h+, retry>=3, offline 2 days | local fixture | Quarantine/recover, no silent discard | P2 | NOT RUN; cần bổ sung regression | DATA-02 |
| REG-14 | Ledger/tombstone | Replay after 2000 ops, stale deleted ID outside cap | synthetic history | No double award/resurrection | P2 | NOT RUN; cần bổ sung regression | DATA-02 |
| REG-15 | Media/SSRF | Hostname, private IP, redirect, DNS-rebind, oversized MIME | mock resolver/opener | Safe fetch or explicit reject, no NameError/private request | P2 | Partial existing unit/browser fixtures; gaps remain | API-01 |
| REG-16 | Raw DOCX | malformed ZIP/XML, IR tables/crops, shared visual, retries/lease | local corpus + mock provider | Bound resources; fail-closed roundtrip; no duplicate job | P1 | Partial existing unit/browser fixtures; gaps remain | AI-01 |
| REG-17 | Operations | Restore backup + rollback, abnormal zero/write alerts | authorized staging | Measured RPO/RTO, no live delete | P2 | NOT RUN; cần bổ sung regression | OPS-01 |
| REG-18 | Build/XSS | Generated parity, TS/lint, rich HTML payloads, browser drag | scratch + synthetic HTML | Build; sanitize safe fields; stable geometry | P2 | Partial existing unit/browser fixtures; gaps remain | ARCH-01 PERF-01 |
| REG-19 | Upload dependencies | Advisory-compatible stack, bounded malformed form fixtures | isolated local runner | No excessive CPU/memory before handler; valid uploads preserved | P1 | NOT RUN; cần bổ sung regression | DEP-01 |

## Module coverage/gaps

| Module/entry | Flow và dependency | Review/coverage gap |
|---|---|---|
| Auth/main/template | Auth callback→role→state/listeners | Guard/epoch/storage tests thiếu; Edge chưa tái hiện |
| Dashboard/Classroom/Students/History/Finance | Split callbacks→workspace transaction; Students→coins/vocab/results | SEC-01/02, DATA-01; không classroom/finance E2E đầy đủ |
| Drive/sharedLinks | teacher metadata→workspace→external URLs | Rules/read privacy và unsafe URL/browser payload cần test |
| Exam Builder | DOCX→parser→preview→quiz doc; folders/bulk API | Unit parser/bulk/direct jobs; cross-tab stale upsert và publication E2E chưa có |
| Student Portal/Quest | quiz filters→exam→result/progress/reward | Filters không auth; quest append/idempotency có unit, server scoring thiếu |
| Active/Pending/Real Exam/SEB | timer/answer/autosave/audio/fullscreen→submit | All question types+Edge/reload/audio Range/SEB integration cần manual; browser clock không trusted |
| Review/Error DNA/AI Copilot | stored result+source→API→explanation/evidence | Unit matching/evidence có; ownership/provider policy/privacy review chưa đầy đủ |
| WritingFeedback | draft→AI→teacher grading/publish→PDF | Draft owner rules hở, local API base/auth caller parity cần browser test |
| Vocab/rewards/live arena | dedicated cards/workspace/live doc→state | Ownership gaps, account isolation/tombstone/replay tests cần bổ sung |
| Raw exam_generator/durable store | IR→schema/solver/critic/render/roundtrip; Storage lease | Test mocks không xác nhận corpus/media fidelity/cost; thiếu Pillow có thể block IR suite |
| PWA/service worker | app shell/static cache; skip media/API | Old SW/version migration + pending attempt reload chưa test Edge |

## Executed checks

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

Frontend build dùng scratch copy, JS/CSS pipeline thật, `publicDir:false`; source/config repo không đổi. Python unit discovery từng file bỏ browser scripts ở lượt đầu; browser scripts nếu chạy được sẽ có dòng riêng. Firebase rules emulator, real Edge, paid-provider integration và production smoke: **NOT RUN**. Không có PASS cho tests chưa thực thi.
