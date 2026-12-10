# IELTS OS

### Exam room usability

The pre-test screen labels Listening, Reading, Writing and Integrated from the declared exam type and displays IELTS scoring units. In the exam room, the candidate name is shown without the full email; preview exit stays on one line. At narrow widths, a visible Part selector provides keyboard access to every section while question navigation remains available. Daily attendance rewards are still claimed during exam preparation, but their nonessential popup is suppressed in the exam context.

Flow-chart text can be selected across multiple nodes while arrows and answer inputs stay in place. Exam Builder compares saved exam content after normalization and keeps edits made during an in-flight save marked as unsaved. DOCX `[CHOICE]` imports require a valid answer marker. See [current audit findings](docs/audit/FINDINGS_REGISTER.md) for remaining release checks.

In the audit branch, Reading gap answers are journaled locally as they are typed and restored only for the same learner, exam and attempt after a reload. Static Flow-chart notes appear in the Notes panel. Teacher controls follow the signed Firebase `teacher` claim; a cached empty workspace waits for server confirmation before showing totals. Vocab Blitz rewards are calculated from a server-created run and answer transcript. If the reward service is unavailable, students can still play but the run cannot earn coins; a banked run can queue for later sync. These application changes are not yet in production.

### IELTS question counts

For Listening/Reading/Integrated, the displayed total and passage ranges count **scoring units**, not stored question objects. A single `CHOICE_MULTIPLE` object with three distinct correct options represents three numbered IELTS questions and up to three raw-score points; the object and saved answer remain single. The student content API exposes `scoringUnitCount` for this question without exposing the answer key, so the real exam permits three selections and displays the same 40-question total as teacher preview and Exam Builder. `src/questionCounting.ts` is the frontend source for question weights, numbering, answered progress and multiple-selection partial credit. Legacy imported answer keys using letters remain supported. Quest question selection still uses object counts because it selects stored records; do not substitute scoring-unit counts into subset bounds without updating the matching server contract. Existing result scores/totals are not rewritten.

New DOCX `[CHOICE_MULTIPLE]` blocks carry a stable `groupId` so adjacent groups using the same option bank remain separate in the editor, exam room and scorer. Older blocks without IDs are split when their instructions or contexts clearly differ; truly identical legacy blocks require teacher review or reimport because their original boundary cannot be inferred.

IELTS OS là ứng dụng web quản lý việc dạy, luyện tập và thi IELTS trên máy tính. Giáo viên quản lý học viên, lịch học, học phí, thư viện đề, giao bài và chấm Writing; học viên làm bài Listening/Reading/Writing/Integrated, xem kết quả và giải thích AI, học từ vựng và hoàn thành Quest. Gói kỳ thi thật điều phối nhiều bài thi theo thứ tự, lịch và chính sách do giáo viên cấu hình.

Repository chứa frontend, API, bộ parser/tạo DOCX, cấu hình Firebase và kiểm thử. Phần lớn business logic và state frontend tập trung trong một template lớn; các tệp `components_split/*.txt` là đoạn TSX được ghép vào template, không phải các component độc lập được import.

## Mục lục

- [Quick Start](#quick-start)
- [Technology Stack](#technology-stack)
- [System Architecture](#system-architecture)
- [Repository Structure](#repository-structure)
- [Core Modules](#core-modules)
- [Developer Navigation Map](#developer-navigation-map)
- [Data & State Management](#data--state-management)
- [Critical Engineering Rules](#critical-engineering-rules)
- [Development Workflow](#development-workflow)
- [Deployment & Environment](#deployment--environment)
- [Documentation Index](#documentation-index)

## Quick Start

### 1. Chuẩn bị

- Node.js **20.19+ trong nhánh 20, hoặc 22.12+**: đây là ràng buộc `engines` của Vite/plugin React đã cài, chính xác hơn yêu cầu Node 20 chung chung trong tài liệu cũ.
- Python 3.11+ theo [Dockerfile](Dockerfile), `venv` và pip. [api/requirements.txt](api/requirements.txt) là danh sách dependency backend dùng trong hướng dẫn này; metadata `api/pyproject.toml` cục bộ đang yêu cầu Python 3.14 và không đồng nhất với Docker.
- Tài khoản Firebase được cấp quyền nếu cần đăng nhập và đồng bộ; provider credentials nếu cần gọi AI.

Đọc [AGENTS.md](AGENTS.md) và [SESSION_HANDOFF.md](SESSION_HANDOFF.md) trước khi sửa. Frontend hiện cấu hình Firebase trực tiếp trong [src/App.template.tsx](src/App.template.tsx), chưa có cấu hình `VITE_*` hay Firebase emulator trong repo. **Chạy local vẫn có thể kết nối dữ liệu thật.** Khi thử thao tác ghi, cần dùng Firebase project thử nghiệm và cấu hình tương ứng, không dùng dữ liệu học viên thật để thử lỗi.

### 2. Cài dependency từ thư mục gốc

Ví dụ PowerShell trên Windows:

```powershell
npm ci
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r api/requirements.txt uvicorn
```

Nếu `python` trỏ vào Windows Store alias không chạy được, dùng interpreter Python đã cài để tạo venv. Nếu `.venv` đã có, dùng trực tiếp interpreter của nó. Trên macOS/Linux, đường dẫn tương đương là `.venv/bin/python`.

### 3. Thiết lập backend environment

Backend đọc `os.environ`; không thấy cơ chế tự nạp `.env`. Thiết lập biến trong cùng terminal chạy backend hoặc qua cấu hình môi trường của IDE/hosting. Không chép secret vào README, mã nguồn hay file được commit.

```powershell
$env:APP_ALLOWED_ORIGINS = "http://localhost:5173"
$env:API_DOCS_ENABLED = "true"
```

Hai biến trên cho phép cấu hình origin và bật `/api/docs`; backend có thể khởi động/đáp ứng `/api/health` mà chưa có credentials. Đăng nhập, quản lý batch/audio, AI và cron cần các biến theo [Deployment & Environment](#deployment--environment). Việc backend khởi động không chứng minh những tích hợp đó đã sẵn sàng.

### 4. Chạy hai terminal

Backend:

```powershell
.\.venv\Scripts\python.exe -m uvicorn api.index:app --reload --port 8000
```

Frontend:

```powershell
npm run dev
```

Mở URL Vite in ra (thường `http://localhost:5173`). `getApiBase()` trong template dùng `http://localhost:8000` khi hostname là `localhost`, `127.0.0.1` hoặc `::1`; ngoài các hostname này dùng API cùng origin. [vite.config.ts](vite.config.ts) không cấu hình proxy backend. Kiểm tra API bằng `http://localhost:8000/api/health`; API docs chỉ bật khi `API_DOCS_ENABLED` có giá trị `1`, `true` hoặc `yes`.

### 5. Build và kiểm thử

Script production trong [package.json](package.json):

```powershell
npm run build
```

Script `node scripts/build.mjs` chọn interpreter từ `PYTHON`, `.venv`, rồi `python3`/`python`; chạy `compile_app.py`, `tsc -b` và Vite theo thứ tự, dừng khi một bước lỗi. Có thể chạy từng bước bằng interpreter venv:

```powershell
.\.venv\Scripts\python.exe compile_app.py
npx tsc -b
npx vite build
```

Ví dụ kiểm thử parser, không cần browser:

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -p "test_exam_structure.py"
```

Suite rộng hơn có thêm dependency kiểm thử: `tests/test_docx_ir.py` dùng Pillow; hai script `*_browser.py` dùng Playwright/Chromium và Vite trên cổng 5173. Chúng chạy ngay khi được import, nên lệnh discovery toàn bộ cũng cần môi trường browser sẵn sàng.

```powershell
.\.venv\Scripts\python.exe -m pip install Pillow playwright
.\.venv\Scripts\python.exe -m playwright install chromium
# Giữ npm run dev đang chạy trên cổng 5173 trước khi discovery toàn bộ.
.\.venv\Scripts\python.exe -m unittest discover -s tests -p "test_*.py"
```

Dùng [requirements-test.txt](requirements-test.txt) cho dependency kiểm thử; có `npm run test:sync` cho membership regression. Runtime có direct pins trong [api/requirements.txt](api/requirements.txt); [requirements.lock](requirements.lock) là constraints cho Docker/local. Vercel Python parser chỉ đọc các package pins trực tiếp trong API requirements. [tests/](tests/) là nơi chọn regression phù hợp; xem quy trình bên dưới trước khi diễn giải kết quả kiểm thử.

## Technology Stack

| Nhóm | Công nghệ và vai trò |
| --- | --- |
| Frontend | React 19, TypeScript 6, Vite 8; CSS và inline styles; i18next/react-i18next cho song ngữ |
| Backend | Python, FastAPI, Uvicorn khi chạy local/container; nhiều endpoint tập trung trong `api/index.py` |
| Database | Cloud Firestore; browser đọc/ghi bằng Firebase SDK, backend dùng Firebase Admin cho các nghiệp vụ được bảo vệ |
| Authentication | Firebase Auth email/password; UI phân vai giáo viên/học viên, backend kiểm quyền theo từng endpoint |
| Storage | Firebase Storage cho audio, raw DOCX, generated artifacts và media; localStorage/IndexedDB cho cache và phục hồi |
| AI | Groq, Cerebras, Gemini, OpenAI; Vertex AI qua service account; routing/fallback khác nhau theo tác vụ |
| Document/media | python-docx, bộ `exam_generator`, Mammoth; ExcelJS cho bảng tính; html2pdf.js và luồng print PDF; FFmpeg/imageio-ffmpeg cho audio |
| UI bổ trợ | Three.js cho nội dung 3D; DOMPurify cho HTML; SVG nội bộ cho icon |
| Testing | Python unittest và mock; Playwright cho regression annotation/drag trong browser; TypeScript build và ESLint |
| Deployment | Vercel static frontend + Python Function; có Dockerfile/script Cloud Run cho backend; Firebase rules triển khai riêng |

Version chính xác lấy từ [package.json](package.json), [package-lock.json](package-lock.json) và [api/requirements.txt](api/requirements.txt), không suy ra từ tên model trong lịch sử cập nhật.

## System Architecture

```mermaid
flowchart LR
    U[Giáo viên / Học viên] --> UI[React / Vite browser]
    UI -->|Email/password| AUTH[Firebase Auth]
    AUTH -->|User / ID token| UI
    UI <-->|SDK + Firebase rules| DB[(Firestore)]
    UI <-->|SDK hoặc signed upload| ST[(Firebase Storage)]
    UI -->|JSON / DOCX / Bearer khi có| API[FastAPI /api/*]
    API -->|Verify ID token khi yêu cầu| AUTH
    API <-->|Admin SDK| DB
    API <-->|Admin SDK / signed tickets| ST
    API --> GEN[exam_generator]
    GEN -->|Provider adapter / parser round-trip| API
    API <-->|AI / OCR / transcription| AI[Groq / Cerebras / Gemini / OpenAI / Vertex]
    API <-->|Media fetch / proxy có kiểm tra URL| EXT[External image / audio hosts]
    UI <--> LOCAL[localStorage / IndexedDB]
    SW[Service worker] -->|App shell / static cache| UI
```

Browser chịu trách nhiệm giao diện, timer, bài làm, phần lớn business logic và đồng bộ workspace trực tiếp với Firestore. API xử lý DOCX, AI, media proxy, upload ticket, batch generation/bulk actions và cleanup; **không phải mọi lần ghi dữ liệu đều đi qua API**.

Firebase Auth trả ID token, `getAuthHeaders()` gửi Bearer khi có. API có guard origin/rate limit và xác thực phụ thuộc endpoint/cấu hình; manager endpoints dùng xác thực Admin riêng. Firebase rules kiểm soát truy cập SDK độc lập với role UI. Xem giới hạn thực tế ở phần Data & State Management.

Luồng DOCX chuẩn: upload → parser trong `api/index.py` → dữ liệu Quiz → kiểm tra trong Exam Builder → lưu Firestore. Luồng raw DOCX AI: direct upload/finalize hoặc batch upload → durable job/lease → source/IR → cấu trúc → Solver/giải thích → validation/repair → render DOCX → parser/media round-trip → review/publish theo policy. Firestore/Storage giữ checkpoint và output; thư mục tạm serverless chỉ là scratch. Đây không phải một queue worker độc lập chạy thường trực: client gọi advance khi có slot; backend xử lý theo lease.

## Repository Structure

```text
src/
  main.tsx                    Bootstrap, error boundary, toast/confirm, PWA
  App.template.tsx            SOURCE OF TRUTH: types, hooks, state, logic chung, shell
  components_split/*.txt      SOURCE OF TRUTH: các khối TSX được chèn vào template
  App.tsx                     GENERATED: không sửa trực tiếp
  WritingFeedback.tsx         Chấm/review Writing, annotation, PDF
  deliveryPolicy.ts           Exam/Practice và chính sách tương thích dữ liệu cũ
  questionTaxonomy.ts         Phân loại câu hỏi theo kỹ năng
  quest.ts                    Mô hình và logic Quest
  publicRelease.ts            Writing types, reward catalog, normalizers
  annotationLayers.ts         Các lớp highlight/note và serialization
  answerDrag.ts               Hành vi kéo thả dùng chung
  index.css, answerDrag.css    Style được import bởi entry/template
  App.css                     File còn trong repo, chưa thấy import hiện hành
api/
  index.py                    FastAPI endpoints, parser, AI router, audio/media
  exam_generation_durable.py  Firestore/Storage state, worker leases, checkpoint
  requirements.txt            Backend dependencies
exam_generator/               Source/IR, schema, grounding, pipeline, DOCX round-trip
public/
  sw.js                       Service worker; bypass API, Firebase, media/Range
  instruction-videos/         Video hướng dẫn có tên versioned
tests/                        Parser, pipeline, sync, AI và browser regressions
compile_app.py                Ghép template + INSERT markers thành App.tsx
package.json                  Scripts và JS dependencies
tsconfig*.json, vite.config.ts TypeScript/Vite configuration
firebase.json                 Trỏ tới firestore.secure.rules và storage.rules
vercel.json                   Function timeout, rewrites, headers, cron
Dockerfile, deploy_cloud_run.sh Backend container và đường deploy bổ sung
```

`compile_app.py` duyệt `.txt`/`.tsx` trong `components_split`, thay marker `/*INSERT_TÊN_FILE*/` trong template rồi ghi `src/App.tsx`. Nó không tự theo dõi thay đổi khi chạy `npm run dev`: sau khi sửa template/split phải regenerate. Các file `.bak_*`, `.backup`, script vá và thư mục mirror/scratch không phải nguồn chuẩn để sửa tính năng.

## Core Modules

Các module dưới đây có entry point trong source; điều đó không xác nhận chúng đã được smoke-test trên production.

| Module | Responsibility | Entry Points | Dependencies |
| --- | --- | --- | --- |
| Auth và app shell | Đăng nhập, role, điều hướng, state chung | [App.template.tsx](src/App.template.tsx), [main.tsx](src/main.tsx) | Firebase Auth, Firestore |
| Quản trị giảng dạy | Dashboard, học viên, lịch/lớp, học phí, lịch sử, tài liệu | [DASHBOARD](src/components_split/DASHBOARD.txt), [STUDENTS](src/components_split/STUDENTS.txt), [CLASSROOM](src/components_split/CLASSROOM.txt), [FINANCE](src/components_split/FINANCE.txt), [HISTORY](src/components_split/HISTORY.txt), [DRIVE](src/components_split/DRIVE.txt) | State và sync trong template |
| Student Portal | Kho đề, kết quả, tiến độ, vocab, coins/inventory | [STUDENT_PORTAL](src/components_split/STUDENT_PORTAL.txt), [publicRelease.ts](src/publicRelease.ts) | QuizResult, Student, Firestore |
| Exam Builder | Thư viện/thư mục, editor, DOCX import, bulk actions, raw AI batch | [EXAM_BUILDER](src/components_split/EXAM_BUILDER.txt), [api/index.py](api/index.py) | Parser, Storage, durable store |
| Phòng thi | Timer, đáp án, Listening, Reading, Writing, annotation, nộp bài | [ACTIVE_EXAM](src/components_split/ACTIVE_EXAM.txt), [PENDING_EXAM](src/components_split/PENDING_EXAM.txt), [deliveryPolicy.ts](src/deliveryPolicy.ts) | State/persistence trong template, audio API |
| Gói kỳ thi thật | Gate hướng dẫn, LR/LRW, lịch, passcode, fullscreen/SEB | [App.template.tsx](src/App.template.tsx) (`realExamSession`, `officialInstructionVideoUrl`), [SEB_GUIDE](src/components_split/SEB_GUIDE.txt) | Builder, phòng thi, video static |
| Review và trợ lý AI | So sánh đáp án, evidence jump, transcript, retry câu sai, khóa phạm vi hỏi đáp IELTS (`review_guard.py`) | [REVIEW_QUIZ](src/components_split/REVIEW_QUIZ.txt), [api/review_guard.py](api/review_guard.py), [api/index.py](api/index.py) (`/api/ai_explain`, `/api/ai_review_chat`, `/api/review_copilot`) | Source context, QuizResult, provider router |
| Writing | Draft, chấm 4 tiêu chí, feedback, publish, PDF | [WritingFeedback.tsx](src/WritingFeedback.tsx), [App.template.tsx](src/App.template.tsx), [api/index.py](api/index.py) (`/api/ai_critique`, `/api/ai_feedback`, `/api/writing_sandbox_coach`) | writingDrafts, media proxy, AI |
| Quest và Live Arena | Giao bài theo chặng, tiến độ và phiên thi tương tác | [TOPIC_ASSIGNMENTS](src/components_split/TOPIC_ASSIGNMENTS.txt), [quest.ts](src/quest.ts), [LIVE_ARENA](src/components_split/LIVE_ARENA.txt) | Workspace, live_arena, Quiz |
| DOCX chuẩn | Parse/import và supplement theo grammar | [api/index.py](api/index.py) (`/api/upload_docx`, `/api/upload_docx_batch`, `/api/upload_docx_supplement`) | python-docx, playbook |
| Raw DOCX AI | Tái tạo cấu trúc, giải bài, grounding, render, kiểm chứng | [pipeline.py](exam_generator/pipeline.py), [structure.py](exam_generator/structure.py), [schema.py](exam_generator/schema.py), [roundtrip.py](exam_generator/roundtrip.py), [durable store](api/exam_generation_durable.py) | Source/IR/media, providers, Firebase Admin |
| Audio/media | Upload trực tiếp, Range proxy, transcription, ảnh | [api/index.py](api/index.py) (`/api/exam-audio/uploads`, `/api/audio/...`, `/api/ai_transcribe`, `/api/image_base64`) | Storage, FFmpeg, Whisper/Gemini, SSRF checks |

**Trạng thái raw DOCX:** mã/API/UI và test đã có, nhưng ghi chú local `pipeline AI.md` đánh dấu paused ngày 2026-09-13 và yêu cầu kiểm thử corpus/provider/browser trước khi phát hành. Ghi chú này bị `.gitignore` loại khỏi Git, nên clone mới có thể không có. Lỗi thiếu đối số `_outline()` được ghi trong đó không còn khớp call site hiện tại; các cam kết fidelity/crop và end-to-end còn cần xác minh. Không coi README này là xác nhận hoàn tất pipeline hoặc cho phép deploy phần đang paused.

## Developer Navigation Map

| Khi cần thực hiện | File/thư mục cần đọc hoặc sửa |
| --- | --- |
| Giao diện giáo viên | Khối tương ứng trong [components_split](src/components_split/); shell và callback trong [App.template.tsx](src/App.template.tsx) |
| Giao diện học viên, kết quả, kho từ | [STUDENT_PORTAL.txt](src/components_split/STUDENT_PORTAL.txt), state/sync trong template |
| Logic phòng thi, chấm/nộp/lưu bài | [App.template.tsx](src/App.template.tsx), [ACTIVE_EXAM.txt](src/components_split/ACTIVE_EXAM.txt), [deliveryPolicy.ts](src/deliveryPolicy.ts) |
| Listening, audio policy, transcript | `ACTIVE_EXAM.txt`, `REVIEW_QUIZ.txt`, audio helpers trong template và [api/index.py](api/index.py); cache trong [sw.js](public/sw.js) |
| Writing | [WritingFeedback.tsx](src/WritingFeedback.tsx), Writing helpers trong template, `ACTIVE_EXAM.txt`, Writing endpoints trong API |
| Highlight/note hoặc kéo thả | [annotationLayers.ts](src/annotationLayers.ts), [answerDrag.ts](src/answerDrag.ts), [answerDrag.css](src/answerDrag.css), `syncHighlightState` và khối Exam/Review |
| Nhập đề DOCX | `parse_docx_to_quiz`, `parse_writing_docx_to_quiz` và upload handlers trong [api/index.py](api/index.py), [playbook](DOCX_FORMATTER_PLAYBOOK.md), [parser conventions](PARSER_CONVENTIONS.md) |
| Thay đổi quy trình tạo đề AI | [exam_generator](exam_generator/), [exam_generation_durable.py](api/exam_generation_durable.py), batch handlers trong template và API |
| Thay prompt/model/fallback AI | Endpoint/router tương ứng trong `api/index.py`; `GENERATOR_SYSTEM` và Solver/Critic trong [pipeline.py](exam_generator/pipeline.py), [providers.py](exam_generator/providers.py) |
| Phân loại dạng bài | [questionTaxonomy.ts](src/questionTaxonomy.ts), taxonomy/parser trong API, dropdown Builder |
| Quest, rewards và coins | [quest.ts](src/quest.ts), [TOPIC_ASSIGNMENTS.txt](src/components_split/TOPIC_ASSIGNMENTS.txt), [publicRelease.ts](src/publicRelease.ts), `applyCoinOperation`/merge trong template |
| Quyền dữ liệu/API | [firestore.secure.rules](firestore.secure.rules), [storage.rules](storage.rules), Firebase `teacher` claim, `_verify_api_request_guard`, `_require_exam_manager` |
| Giao diện toàn hệ thống/song ngữ | [index.css](src/index.css), inline styles, i18next resources và `tx` trong template/split; [App.css](src/App.css) hiện chưa thấy được import |
| Lưu/khôi phục/đồng bộ dữ liệu | `performSyncData`, snapshot handlers, journals, `persistVocabCards` trong template; [publicRelease.ts](src/publicRelease.ts) |
| Build, cache, deploy | [compile_app.py](compile_app.py), [package.json](package.json), [sw.js](public/sw.js), [vercel.json](vercel.json), [Dockerfile](Dockerfile) |

## Data & State Management

### Application state và dữ liệu chính

`App.template.tsx` dùng React hooks (`useState`, refs, effects, memo) và các kiểu `Student`, `Quiz`, `QuizResult`, `Session`, `TopicAssignment`, `RealExamPackage`. Các split dùng chung biến/hàm trong scope sau khi compile; trước khi đổi một callback phải tìm cả template và split. Không thấy Redux/Zustand trong dependencies.

| Đường dẫn Firestore | Vai trò |
| --- | --- |
| `ielts_workspace/trung_linh_data` | Shared workspace: học viên, lịch, giao dịch, kết quả, assignments, rewards, metadata và tombstones |
| `ielts_workspace/trung_linh_data/quizzes/{quizId}` | Mỗi đề một document để tránh giới hạn document lớn; vẫn có logic tương thích dữ liệu legacy |
| `ielts_workspace/trung_linh_data/writingDrafts/{draftId}` | Draft Writing/attempt và thời hạn lưu |
| `ielts_workspace/trung_linh_data/audioUploads/{uploadId}` | Ticket/metadata upload audio |
| `ielts_workspace/trung_linh_data/examBulkOperations/{opId}` | Audit/idempotency của thao tác hàng loạt |
| `ielts_workspace/live_arena` | Phiên Live Arena |
| `ielts_students/{uid}` và các collection `cards`, `attempts`, `writingDrafts` | Dữ liệu học viên theo Firebase UID; các lệnh điểm/xu đi qua API xác thực. Legacy `ielts_vocab/{studentKey}` còn dùng cho tương thích/di chuyển. |
| `ielts_exam_generation_batches`, `ielts_exam_generation_jobs`, `ielts_exam_generation_media`, `ielts_exam_generation_worker_slots` | Durable raw-DOCX state qua backend Admin SDK; SDK client bị default-deny nếu không có rule riêng |

### Đồng bộ, tiến độ và phục hồi

Firestore listeners (`onSnapshot`) đưa workspace/quizzes/vocab vào state. SDK dùng persistent IndexedDB với multi-tab, fallback memory khi không hỗ trợ. localStorage giữ exam state, real-exam session, Writing draft, thao tác chờ ghi và bản dự phòng. `performSyncData`/transaction, revision, union và tombstone xử lý xung đột; journals chỉ được xóa khi có xác nhận phù hợp từ server. Có cache offline không đồng nghĩa mọi tính năng AI/upload hoạt động offline.

Đáp án/timer/annotation được lưu để khôi phục phiên; kết quả vào `quizResults`, Quest có progress/attempt liên kết. Khi sửa highlight/note phải đồng bộ `activeExam.questions` và `activeExam.sections[].questions`, bảo toàn gap marker và media tách khỏi khối text. Vocab dùng union theo ID và `vocabTombstones`; inventory dùng `revokedPermanents` để vật phẩm đã thu hồi không sống lại.

### Authentication và authorization thực tế

UI dùng Firebase ID token custom claim `teacher: true` để hiển thị role; lỗi xác minh dẫn tới trạng thái thử lại. `_require_exam_manager` và guard teacher cũng kiểm verified token/allow-list cấu hình. Hậu tố email không cấp quyền trong UI hoặc Storage rules.

General API guard yêu cầu Firebase ID token, kiểm revoked token và fail-closed nếu thiếu Admin credentials. Origin không thay thế xác thực. Mutation API được xác thực trước khi parse body; endpoint teacher được kiểm role trước quota. Limiter phút dùng verified UID, đồng thời paid routes có request-unit budget theo UID/ngày và toàn hệ thống trong Firestore. Các endpoint stream audio/media công khai theo thiết kế vẫn có chính sách riêng.

Workspace chỉ được ghi khi tài khoản hiện tại đã hydrate từ server; lỗi/missing/malformed data không được biến thành khởi tạo workspace rỗng. Dữ liệu cache hợp lệ vẫn có thể hiển thị; thao tác offline được giữ trong journal. Retry intents quá hạn/thiếu timestamp hoặc quá số lần tự retry bị tạm ngưng, không bị xóa khỏi storage.

[firestore.secure.rules](firestore.secure.rules) là ruleset Firestore đang được `firebase.json` chọn: workspace do giáo viên quản lý, dữ liệu học viên theo UID và lệnh điểm/xu qua API. Bản [storage.rules](storage.rules) đang chuẩn bị phát hành giữ quyền đọc cho tài khoản đăng nhập ở `exam-audio`/`exam-generation` như production hiện hành, nhưng chỉ teacher claim được ghi; Admin SDK bypass client rules. Quy tắc đang chạy trên cloud có thể khác file repo: xem [biên bản audit](docs/audit/FULL_SYSTEM_AUDIT.md) và kiểm bằng Firebase Rules API trước khi triển khai.

Chi tiết merge và bài học mất dữ liệu nằm trong [SESSION_HANDOFF.md](SESSION_HANDOFF.md). Đề xuất tách dữ liệu theo UID trong [SECURITY_STABILITY_FOLLOWUPS.md](SECURITY_STABILITY_FOLLOWUPS.md) là hướng cải thiện, chưa phải schema đã triển khai.

## Critical Engineering Rules

**Bắt buộc theo AGENTS/handoff và hợp đồng đang dùng:**

1. Sửa template/split; không sửa `src/App.tsx` tự sinh. Sau thay đổi chạy `compile_app.py`, rồi `npx tsc -b`. `npx tsc --noEmit` ở root không thay thế được vì root tsconfig có `files: []`.
2. Không để snapshot giáo viên ghi đè nguyên mảng dữ liệu học viên. Giữ union/tombstone, revision, transaction và journal đến xác nhận server; bảo toàn dữ liệu legacy khi normalize.
3. Sửa exam persistence phải giữ đồng bộ câu hỏi phẳng/section, annotation IDs, marker gap, media và attempt identity. Với lỗi tái diễn, tìm hàm trùng tên/logic trùng, cache và merge thiếu field trước khi vá.
4. Service worker phải bypass media/Range và API/Firebase. Không đưa audio stream vào cache-first. Video tên versioned có cache immutable một năm: thay nội dung phải đổi version/URL; không thay asset đề bằng ảnh/video bị cắt mất nội dung.
5. Audio lớn upload browser → Storage bằng ticket ngắn hạn → complete kiểm tra file; không đẩy body audio lớn qua Vercel. Transcription link nội bộ phải resolve Storage trực tiếp, không self-fetch qua proxy API.
6. Không dùng role UI làm quyền server; giữ guard, token verification, URL/SSRF checks và file-validation gates. Không commit credentials, dữ liệu học viên, scratch outputs hay secret vào tài liệu.
7. Giữ tương thích Exam/Practice qua [deliveryPolicy.ts](src/deliveryPolicy.ts); legacy không có cờ Practice rõ ràng mặc định Exam. Không tự bỏ restriction hoặc đổi scoring khi chỉnh presentation.
8. Raw AI generation phải fail-closed ở schema/grounding/media/parser gates; giữ bounded retries/workers/repair, cache và deadline. Không publish bài thiếu answer/evidence contract. GCP quota counter hiện chỉ trong process, không phải hạn mức billing toàn hệ thống.
9. Theo convention UI hiện hữu: icon SVG, không emoji trang trí; Manuscript/Editorial cho workspace, phong cách học thuật của login/exam; giữ EN/VI, responsive, loading/saved/dirty guard ở editor. Đọc skill/design context phù hợp trước task UI lớn.
10. Tính năng/hành vi mới cập nhật README; hạ tầng/build/cache/storage/quy chuẩn cập nhật handoff; backend/parser/DOCX cập nhật playbook trong cùng thay đổi. Không báo hoàn tất hoặc commit khi tài liệu liên quan chưa đồng bộ.

**Khuyến nghị:** dùng test project và fixture để tái hiện; chọn regression theo module; đánh giá chi phí/độ trễ trước khi tăng concurrency/token/model tier. Đây là hướng thực hành, không phải một cơ chế quota tập trung đã có.

## Development Workflow

1. Xác định module bằng Navigation Map; đọc AGENTS, handoff và các tài liệu chuyên biệt. Dùng `git status --short` để nhận biết thay đổi có sẵn.
2. Theo callback từ split về template/API. Kiểm tra cả renderer Exam, Preview và Review nếu sửa câu hỏi hoặc media; kiểm tra compatibility paths trước khi thay format lưu.
3. Sửa source of truth. Regenerate `App.tsx` nếu template/split thay đổi, rồi chạy `npx tsc -b`; production build theo Quick Start. `npm run lint` có trong repo nhưng không thay thế typecheck/build.
4. Chạy tests liên quan trong [tests/](tests/): ví dụ `test_flowchart_highlight_sync.py`, `test_highlight_header_media_resilience.py`, `test_matching_features_grouping.py`, `test_audio_upload_and_transcription.py`, `test_writing_docx_import.py`, `test_bulk_firestore_transactions.py`.
5. Với annotation/drag, chạy browser scripts có Vite/Chromium; với raw DOCX, kiểm source/IR, schema, grounding, provider routing, durable lease và parser/media round-trip. Mock/unit pass không xác nhận fidelity trên corpus thật hoặc provider thật.
6. Kiểm regression trên test data: đổi passage/section, reload/reconnect, nhiều tab, nộp bài, replay policy, publish feedback tùy phạm vi. Đồng bộ tài liệu, kiểm diff và loại scratch/secret trước commit.

Thay đổi chỉ Markdown cần kiểm link, file reference, command/config và bảo toàn lịch sử; không regenerate application chỉ để kiểm tài liệu. Quy trình này không tự cho phép deploy hay thao tác production.

## Deployment & Environment

### Topology và pipeline

[vercel.json](vercel.json) khai báo Function `api/index.py` tối đa 300 giây, rewrite `/api/*` vào backend, route SPA về `index.html`, security headers và cache tutorial videos. Frontend build vào `dist` qua Vite; `package.json` ghép source trước TypeScript/Vite. Repo không khai báo một pipeline CI bằng workflow GitHub Actions.

[Dockerfile](Dockerfile) chạy Uvicorn với 2 workers trên cổng `PORT` (mặc định 8080), cài FFmpeg và copy `api`/`exam_generator`. [deploy_cloud_run.sh](deploy_cloud_run.sh) có cấu hình Singapore, min 0/max 4 instances và timeout 900 giây. Đây là đường triển khai backend bổ sung; frontend hiện không có biến base URL trỏ Cloud Run, nên script không chứng minh production đang dùng topology đó. Hosting/runtime và secret thực tế phải được xác nhận trong môi trường triển khai.

### Environment theo tính năng

Tất cả tên dưới đây có trong source. Biến server phải đặt trong process backend hoặc hosting settings; không đưa service account/provider keys vào frontend.

| Biến | Khi cần / hành vi |
| --- | --- |
| `APP_ALLOWED_ORIGINS`, `API_DOCS_ENABLED` | CORS và API docs; localhost có logic riêng. Docs mặc định tắt |
| `FIREBASE_SERVICE_ACCOUNT_JSON` | Chuỗi JSON service account cho Admin token verification, batch/audio và maintenance |
| `FIREBASE_STORAGE_BUCKET` | Bucket đã provision; mặc định có tên project trong source. Tên đúng không tự tạo bucket |
| `EXAM_MANAGER_EMAILS`, `TEACHER_EMAILS` | Allow-list cấp quyền teacher API, hoặc dùng verified `teacher` claim; domain UI không đủ |
| `GROQ_API_KEY`, `CEREBRAS_API_KEY`, `GEMINI_API_KEY` / `GOOGLE_API_KEY`, `OPENAI_API_KEY` | Provider credentials theo endpoint; `_api_key_pool` hỗ trợ nhiều key, hậu tố `_2`…`_8` và dạng plural ở các đường dùng pool. Không mặc định mọi caller đều dùng pool |
| `GROQ_MODEL`, `CEREBRAS_MODEL`, `GEMINI_MODEL`, `GROQ_WHISPER_MODEL` | Model override; Writing/vocab/transcription còn có override riêng trong API |
| `ENABLE_GCP_VERTEX`, `GCP_PROJECT_ID`, `GCP_VERTEX_LOCATION`, `GCP_DAILY_REQUEST_CAP` | Vertex bằng service account; cờ mặc định bật nhưng cần credentials; cap mặc định 800 theo process |
| `AUDIO_UPLOAD_CORS_ORIGINS`, `AUDIO_PUBLIC_ORIGIN`, `API_PUBLIC_ORIGIN` | Origin upload/proxy audio; initializer kiểm/merge bucket CORS, cần quyền metadata/CORS tương ứng |
| `MAX_AUDIO_UPLOAD_BYTES`, `MAX_AUDIO_TRANSCRIPTION_SOURCE_BYTES` | Mặc định upload 512 MiB, nguồn transcription 384 MiB; complete còn kiểm MIME/size/signature |
| `MAX_AUDIO_TRANSCRIPTION_SECONDS`, `MAX_AUDIO_TRANSCRIPTION_CHUNKS`, `MAX_AUDIO_TRANSCRIPTION_WORKERS` | Hiện mặc định 3600 giây, 8 chunks, 2 workers; không dùng con số 45 phút/5 chunks trong ghi chú cũ |
| `MAX_DOCX_UPLOAD_BYTES`, `MAX_DOCX_UNCOMPRESSED_BYTES` | Parser upload chuẩn mặc định 100 MiB/250 MiB; **raw generation riêng** trong `exam_generator/source.py` giới hạn 20 MiB/60 MiB và 2500 ZIP members |
| `EXAM_GENERATION_MEDIA_BASE_URL` | Canonical HTTPS origin cho generated media |
| `EXAM_GENERATION_STATE_DIR`, `EXAM_GENERATION_MAX_WORKERS`, `EXAM_GENERATION_QUESTION_WORKERS`, `EXAM_GENERATION_MAX_REPAIRS` | Local pipeline state và bounded workers/repair; server durable store vẫn dùng Firestore/Storage |
| `EXAM_GENERATION_PROVIDER_ATTEMPTS`, `EXAM_GENERATION_PROVIDER_TIMEOUT`, `EXAM_GENERATION_LEASE_MS` | Retry/deadline/lease cho raw pipeline; xem clamp/default tại call site |
| `VOCAB_SOURCE_CHARS`, `VOCAB_CLASSIFY_PASS`, `VOCAB_CATEGORY_REFILL`, `VOCAB_MAX_REFILL_ATTEMPTS` | Kích thước nguồn, classify/refill vocabulary |
| `FFMPEG_BINARY`, `FFPROBE_BINARY` | Override binary khi cần; backend có fallback imageio-ffmpeg cho FFmpeg |
| `AI_DAILY_USER_UNITS`, `AI_DAILY_GLOBAL_UNITS` | Budget reservation mặc định 500/user và 20000/global mỗi ngày UTC; Firestore counters, không phải USD cap |
| `MAX_JSON_REQUEST_BYTES`, `MAX_SCAN_UPLOAD_BYTES` | JSON mặc định 2 MiB, scan mặc định 100 MiB/file; limits trước parser và read bound cho scan |
| `CRON_SECRET` | Bearer secret bắt buộc cho maintenance; không gọi endpoint cleanup để thử health |

Model/prompt/runtime knobs đầy đủ nằm trong [api/index.py](api/index.py), [pipeline.py](exam_generator/pipeline.py) và [providers.py](exam_generator/providers.py); không coi danh sách này là mẫu `.env` đầy đủ cho mọi provider.

### Phát hành và retention

Luồng phát hành được tài liệu hóa trong repo là build → `git push origin main` → `vercel --prod` với Vercel CLI/tài khoản/project đã được cấu hình. Push có thể kích hoạt tích hợp hosting nếu được bật bên ngoài repo; xác minh trước để tránh deploy trùng. Firebase rules theo [firebase.json](firebase.json) cần quy trình triển khai Firebase riêng, không tự được áp dụng bởi Vite build.

Chỉ phát hành khi được giao: kiểm TypeScript/build/tests phù hợp, review env/rules và dữ liệu tương thích; sau deploy kiểm URL, `/api/health`, media Range và luồng thi thật theo handoff. Health chỉ trả status/timestamp, không kiểm toàn bộ Firebase/AI integrations.

Cron `0 3 * * *` gọi `/api/maintenance/cleanup_attempts` lúc 03:00 UTC (10:00 Việt Nam). Code xóa attempt thường sau 30 ngày từ submission, Writing sau thời hạn tính theo feedback đã publish, và draft hết hạn; dùng Admin transaction/batch và `CRON_SECRET`. Không chạy cron thủ công trên production để kiểm tài liệu.

## Trạng thái remediation

Bản sửa đã triển khai trên Vercel gồm membership merge có explicit deletion, hydration/UID epoch guards, replay không xóa journal, catalog migration không overwrite/clear legacy data, API auth trước parse, upload limits, budget bền vững và PDF proxy có token. WritingFeedback được lazy-load; build hỗ trợ Windows không phụ thuộc alias `python3`.

**Đã triển khai hoàn chỉnh ranh giới dữ liệu theo UID (`firestore.secure.rules`) trên production (2026-12-03) — đóng SEC-01 & SEC-02.** Toàn bộ luồng học viên chạy qua `/api/student/*` và `ielts_students/{uid}` (đồng bộ Live Arena, kết quả thi, Writing, Quest và phần thưởng 2 chiều với workspace giáo viên qua Admin SDK). Đã sao lưu production trước khi migrate, gắn claim `teacher: true` cho tài khoản giáo viên, migrate không hủy dữ liệu (`ielts_workspace/trung_linh_data` giữ nguyên), deploy `https://ieltsos.vercel.app` (`dpl_8W8wbhRadpAdxGkkChqzTwFrxYRH`), bật `firestore.secure.rules` trên `ielts-os`, và xác minh smoke test trực tiếp trên production. Xem [release acceptance](docs/audit/STUDENT_ROLLOUT_ACCEPTANCE.md), [migration checklist](docs/audit/SECURITY_MIGRATION.md), [agent handoff](docs/audit/SECURITY_AGENT_HANDOFF_2026-11-30.md) và [operations runbook](docs/audit/OPERATIONS_RUNBOOK.md).

Ở nhánh này, mọi thao tác đọc/ghi của học viên chạy qua `/api/student/*` và UID collections (`writingDrafts`, `cards`); `syncData` và `syncLiveArena` chặn hoàn toàn ghi shared workspace từ tài khoản `STUDENT`. Lệnh nộp bài và các cập nhật không đồng bộ khi mất mạng được xếp vào hàng đợi cục bộ theo UID (`ielts_student_cmd_queue_<uid>`) với `requestId`/`attemptId` cố định và tự phát lại theo thứ tự FIFO khi có mạng trở lại.

## Documentation Index

| Document | Purpose | When to read |
| --- | --- | --- |
| [AGENTS.md](AGENTS.md) | Luật coding agent, source sinh, nghĩa vụ cập nhật tài liệu | Trước mọi thay đổi |
| [SESSION_HANDOFF.md](SESSION_HANDOFF.md) | Bàn giao, merge/persistence/cache, bài học regression | Trước sửa code, đặc biệt lỗi mất dữ liệu/audio; tiêu đề ngày không phản ánh mục cập nhật mới nhất |
| [CHANGELOG.md](CHANGELOG.md) | Lịch sử cập nhật đã tách từ README; giữ ngày và chi tiết gốc | Tra cứu thay đổi; không dùng như cấu hình hiện hành |
| [DOCX_FORMATTER_PLAYBOOK.md](DOCX_FORMATTER_PLAYBOOK.md) | Grammar tạo DOCX, parser hazards, preflight, audio API | Backend/parser/import/export; phần allow-list/giới hạn có thể cũ, đối chiếu source |
| [PARSER_CONVENTIONS.md](PARSER_CONVENTIONS.md) | Quy ước map/diagram bổ sung | Khi chỉnh dạng bài; mô tả TEXT_BOXES không bao quát chế độ BOTTOM_INPUTS mới |
| [SECURITY_STABILITY_FOLLOWUPS.md](SECURITY_STABILITY_FOLLOWUPS.md) | Backlog security/data isolation/performance | Khi lập kế hoạch hardening; mô tả API public/no rate limiter và chưa có rules đã lỗi thời |
| [CLAUDE.md](CLAUDE.md) | Quy tắc cho agent khác, nhắc generated source | Khi dùng agent đó; AGENTS có thêm nghĩa vụ tài liệu |
| [data.md](data.md) | Mẫu nội dung đề Reading có parser tags/citation markers | Tham khảo input; không phải architecture/schema specification |

Ghi chú `pipeline AI.md` tồn tại ở checkout này nhưng bị ignore, không đặt relative link như tài liệu bảo đảm có trong clone. Nên hợp nhất trạng thái kiểm chứng raw-DOCX vào handoff được version-control sau khi xử lý backlog. Nội dung lịch sử trong các tài liệu cũ vẫn được giữ; khi có mâu thuẫn, source/config hiện tại là căn cứ kỹ thuật.
