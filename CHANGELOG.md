# Changelog

## 2026-12-11 — Audit follow-up in progress

- New DOCX multiple-selection blocks receive a stable `groupId`; distinct adjacent blocks with a shared option bank no longer merge. Older records are split only when instructions/context establish a boundary. No historical scores are rewritten.
- Reading gap answers are journaled on input for same-attempt reload; static Flow-chart notes are listed, editable and removable in Notes.
- Teacher UI role now follows the Firebase custom claim. An empty cache snapshot no longer confirms an empty teacher workspace before the server responds.
- Vocab Blitz coin awards use server-issued prompts and a verified transcript with idempotent offline banking; Storage writes require the teacher custom claim. Vocab Blitz still needs authenticated acceptance before application release.
- Đối chiếu Rules API production phát hiện quy tắc đang chạy cho mọi tài khoản đăng nhập ghi `exam-audio` và `exam-generation`. Bản quy tắc tương thích giữ quyền đọc hiện có của cả hai path, chỉ siết quyền ghi theo teacher claim; ma trận emulator và production dry run đều qua. Staging không có Storage bucket.
- Đã deploy riêng Storage ruleset `0bc9511e-...` lên production và đọc lại Rules API xác nhận khớp file; đồng bộ file vào `main` tại `a1d3dc4`. Các sửa ứng dụng và Blitz vẫn ở nhánh audit.

## 2026-12-11 — Local full-system audit, chưa phát hành

- Sửa trạng thái chưa lưu giả trong Exam Builder bằng so sánh nội dung chuẩn hóa và xác nhận revision; giữ các chỉnh sửa mới phát sinh khi đang lưu.
- Tách vùng tô sáng qua nhiều ô Flow-chart thành các đoạn chữ hợp lệ, không bọc mũi tên hay ô nhập; thêm kiểm thử trình duyệt.
- Chặn import `[CHOICE]` thiếu hoặc không khớp đáp án thay vì tự gán A; giữ `*A` hợp lệ.
- Đồng bộ cách đếm và chấm hai nhóm `CHOICE_MULTIPLE` liền nhau có `groupId` khác nhau ở frontend và backend; sửa bộ đếm trong Exam Builder.
- Báo cáo các rủi ro còn mở tại [findings register](docs/audit/FINDINGS_REGISTER.md); chưa deploy hoặc sửa dữ liệu production.

Lịch sử và ghi chú triển khai được chuyển từ README cũ. Các mục có ngày được xếp mới nhất trước; không gán thêm phiên bản hoặc ngày cho các mục thiếu dữ liệu. Nội dung gốc được giữ để tra cứu, bao gồm các mô tả/giới hạn từng được công bố; chúng không xác nhận trạng thái production hiện tại.

Hướng dẫn hiện hành, kiến trúc và các quy tắc còn hiệu lực nằm trong [README.md](README.md), [AGENTS.md](AGENTS.md), [SESSION_HANDOFF.md](SESSION_HANDOFF.md) và [DOCX_FORMATTER_PLAYBOOK.md](DOCX_FORMATTER_PLAYBOOK.md). Khi có khác biệt, đối chiếu source/config. Đặc biệt không dùng các mô tả cũ về ownership Firestore, allow-list hay giới hạn transcription làm hợp đồng hiện tại.

## 2026-11-28 — Local remediation, chưa phát hành

### Fixed

- Bảo toàn student IDs khi payload rỗng/cũ; xóa chỉ bằng marker tường minh. Chặn workspace write trước server hydration và sau account switch; ngăn cache/malformed snapshot khởi tạo dữ liệu rỗng.
- Replay dùng callback hiện tại, giữ failed/stale journals để phục hồi; catalog migration không overwrite exam mới hơn hoặc xóa legacy blob.
- Sửa hostname resolver typo, auth token cho PDF chart proxy và API base khi chạy local; tách mock HTTP/DNS khỏi transport thật trong tests.

### Security / Changed

- API fail-closed token/teacher permissions trước body parsing, giới hạn body theo route, Firestore budget và idempotent file reservation; quota pause/resume.
- Pin runtime/test dependency, build script hỗ trợ Windows, lazy-load WritingFeedback.
- Thêm planner/rules UID ở trạng thái staged. Chưa thay schema active hoặc deploy; SEC-01/02 và cloud acceptance chưa đóng.

## 2026-11-08

### Fixed / Changed

#### Bỏ Cảnh Báo DevTools Khi Zoom & Khắc Phục Lỗi Duplicate Header / Mất Ảnh Khi Highlight Nhóm Câu Hỏi — 2026-11-08

- **Bỏ cảnh báo DevTools khi Zoom in / Zoom out**:
  - Gỡ bỏ hoàn toàn logic kiểm tra chênh lệch kích thước màn hình cửa sổ (`inspectDimensions`). Thao tác phóng to / thu nhỏ trình duyệt bằng phím tắt (Ctrl + / Ctrl -) hoặc pinch-to-zoom trên touchpad/màn hình cảm ứng không còn bị hệ thống nhận diện nhầm là mở DevTools hay gian lận thi cử.
  - Tiếp tục duy trì bảo mật phòng thi: chặn phím tắt F12, Ctrl+Shift+I/J/C và chặn menu chuột phải.
- **Khắc phục lỗi nhân đôi tiêu đề (Duplicate Header) khi học sinh highlight text nhóm câu hỏi**:
  - Sửa lỗi regex nhận diện tiêu đề bị vô hiệu khi có thẻ `<span class="student-highlight">` xen vào giữa các từ. Tự động bóc tách thẻ inline HTML trước khi kiểm tra tiêu đề nhóm câu hỏi trong cả bài thi trực tiếp (`ACTIVE_EXAM.txt`) và màn hình xem lại (`REVIEW_QUIZ.txt`).
- **Khắc phục lỗi mất ảnh (Diagram/Map/Plan) khi học sinh highlight trong nhóm câu hỏi**:
  - Tích hợp cơ chế bảo toàn media tự động (`preserveVisualMedia`) trong `syncHighlightState` (`src/App.template.tsx`). Khi học sinh quét highlight trong phần hướng dẫn hoặc ngữ cảnh có hình ảnh bị ẩn để render riêng ở cột visual, thẻ ảnh `<img>` và đường dẫn media được bảo toàn 100%, không bị chuỗi highlight mới ghi đè làm mất ảnh.

## 2026-11-06

### Fixed / Changed

#### Tái Cấu Trúc Khối Matching Features Trong Review Quiz — 2026-11-06

- **Khắc phục lỗi Matching Features bị vỡ khối, cồng kềnh trong Review Quiz**:
  - Sửa lỗi DOCX Parser nhận diện nhầm từ `"notable"` thành `"NOTES"`, chuẩn hoá nhận diện ranh giới từ (`\bnotes?\b`, `\btables?\b`, `\bforms?\b`) và gán chuẩn xác `MATCHING_FEATURES`.
  - Nâng cấp thuật toán gom nhóm `rvContiguousGroups` trong Review Quiz dựa trên dấu vân tay options và loại câu hỏi, đảm bảo các câu hỏi trong cùng một bài Matching Features (ví dụ Câu 34-37) luôn được gom vào một khối duy nhất.
  - Thiết kế giao diện Review tinh gọn mới cho Matching Features: hợp nhất tiêu đề, chỉ dẫn và bảng chú giải ("LIST OF STUDIES") vào 1 card duy nhất; các câu hỏi được xếp thành từng hàng tinh gọn với ô hiển thị kết quả và ngăn kéo giải thích mở rộng ngay tại chỗ, tiết kiệm tối đa diện tích hiển thị và chấm dứt hiện tượng lặp lại bảng chú giải.

#### Sửa Lỗi Highlight Mất Ô Input Điền Đáp Án Dạng Flow-chart — 2026-11-06

- **Khắc phục triệt để lỗi mất ô input khi quét highlight/note câu hỏi Flow-chart**:
  - Tách bạch định danh phân đoạn dữ liệu trước gap (`flowText:${q.id}:before`) và sau gap (`flowText:${q.id}:after`).
  - Nâng cấp bộ đồng bộ highlight `syncHighlightState` bảo toàn marker gap `[1]` và các phần văn bản đối ứng khi thí sinh tô sáng ở bất kỳ vị trí nào trong câu.
  - Thiết lập lưới bảo vệ gap: luôn luôn duy trì và hiển thị ô nhập đáp án cho thí sinh ngay cả khi câu hỏi bị mất marker trong chuỗi nguồn.

## 2026-11-04

### Fixed / Changed

#### Sửa Lỗi Xuống Dòng Gap Flow-chart & Thêm Giao Diện Tự Động Cho Diagram Labelling — 2026-11-04

- **Sửa triệt để lỗi Flow-chart xuống dòng vô tội vạ**:
  - Khắc phục xung đột CSS căn giữa `:not(td):not(th)[style*="text-align: center"]` ép `display: block !important` lên ô nhập khiến gap bị ngắt dòng và đứng riêng một mình.
  - Loại trừ toàn bộ các phần tử inline (`input`, `span`, `button`, `label`, `a`) khỏi rule block; ép `display: inline-block !important; vertical-align: middle;` cho ô nhập Flow-chart. Câu văn và ô nhập giờ đây hiển thị liền mạch, tự nhiên như tài liệu thi gốc.
- **Thêm giao diện chuẩn IELTS on Computer cho Diagram Labelling (`BOTTOM_INPUTS`)**:
  - Không cần mất công kéo thả text box thủ công trên hình vẽ.
  - Hình ảnh diagram hiển thị sắc nét ở trên; hàng các ô nhập xếp theo đúng thứ tự câu hỏi ngay bên dưới với khoảng cách đều đặn, chuẩn xác.
  - Mỗi ô nhập có số thứ tự in đậm ở chính giữa. Khi thí sinh click vào gõ đáp án, số thứ tự tự động biến mất và hiển thị nội dung vừa nhập.
  - Bổ sung nút chuyển đổi chế độ trong Exam Builder để giáo viên tùy chọn nhanh chóng giữa chế độ Tự động (Khuyên dùng) và Thủ công.

## 2026-10-30

### Fixed / Changed

#### Tái Cấu Trúc Khoa Học Tab Results & Review — Lọc Bỏ Quest & Triệt Tiêu Scroll Vô Tận — 2026-10-30

- **Lọc sạch bài tập Quest khỏi Results & Review (`isQuestResult`)**:
  - Loại bỏ hoàn toàn các bài tập mini-quest / chuyên đề ngắn khỏi tab Kết quả & Review (`examRoomTab === "results"`), quy hoạch độc quyền tab này cho các bài thi chính thức (Full Test & Section Test). Các bài tập chuyên đề được xem lại trực tiếp trong tab Chuyên đề (`portalTab === "quests"`).
- **Thanh chỉ số tổng quan (KPI Strip)**:
  - Tích hợp 4 thẻ tóm tắt nhanh hiệu suất theo kỹ năng đang chọn: Tổng lượt/đề đã làm, Band cao nhất, Band trung bình và Ngày thi gần nhất.
- **Thanh công cụ tìm kiếm, lọc Band và sắp xếp**:
  - Tra cứu thời gian thực theo tên đề thi (`stResultSearch`), phân loại điểm số (`ALL`, `Band ≥ 7.0`, `< 6.0`), và chuyển đổi sắp xếp (`Mới nhất` / `Điểm cao nhất`).
- **Gom nhóm theo đề thi (Exam Grouping) & Ngăn kéo lịch sử (Attempt Drawer)**:
  - Thay vì danh sách phẳng lặp lại nhiều dòng cho cùng một đề thi, hệ thống tự động gộp các lượt làm của cùng một bài thi vào 1 thẻ gọn gàng.
  - Hiển thị điểm số lần mới nhất, huy hiệu số lần làm bài và độ tiến bộ (+1.0 band ↗); cho phép bấm mở ngăn kéo lịch sử để xem lại bất kỳ lượt làm cũ nào.
- **Phân trang khoa học (6 đề thi / trang)**:
  - Chấm dứt hoàn toàn hiện tượng cuộn chuột vô tận, giao diện luôn vừa vặn trong khung nhìn.

#### Sửa Triệt Để Lỗi Định Vị Dẫn Chứng (Evidence Jump) Cho Matching Headings — 2026-10-30

- **Khắc phục lỗi cuộn nhầm đoạn & không highlight khi bấm dẫn chứng AI**:
  - Gán `id="paragraph-block-${paragraphLetter}"` và `data-paragraph-body="true"` vào thẻ `<div>` chứa thân đoạn văn trong layout Matching Headings.
  - Loại bỏ hoàn toàn fallback index mảng trong `rvFindParagraphBlock`; bổ sung helper `rvResolveTargetParagraph` phân giải chính xác chữ cái đoạn văn từ AI explanation/question metadata.
  - Cải tiến `rvJumpToEvidence` với `buildFlexibleMatcher` (hỗ trợ ngoặc kép cong, dấu gạch ngang, khoảng trắng không ngắt), tự động fallback tìm kiếm toàn bài nếu không tìm thấy trong container đoạn, và cuộn chuẩn xác tới thẻ `<mark>` được tô màu kèm hiệu ứng chớp sáng `rv-evidence-pulse`.

#### Chuẩn Hóa Chẩn Đoán Điểm Yếu Sư Phạm (Error DNA) — Triệt Tiêu Dẫn Chứng Vụn Vặt & Chỉ Số Khó Hiểu — 2026-10-30

- **Tập trung 100% vào phân tích tư duy & cơ chế bẫy (Pedagogical Weakness Diagnosis)**:
  - Cắt bỏ hoàn toàn việc trích dẫn câu hỏi cũ, số thứ tự đoạn (như Paragraph 14, Đoạn 3) hoặc chỉ số đáp án ('2 instead of 0', 'i instead of vi').
  - Đi sâu vào bản chất nhận thức: thói quen đọc lướt tìm từ khóa bề nổi mà bỏ qua từ hạn định/phủ định, nhầm lẫn chi tiết hỗ trợ với luận điểm chính, hoặc suy diễn vượt ngoài văn bản.
- **Bộ lọc Backend (`_clean_trap_detail`) & Vệ sinh Frontend (`cleanTrapDetailClient`)**:
  - Tự động làm sạch các câu/mệnh đề trích dẫn ví dụ vụn vặt; chuyển đổi các chỉ số mảng thô trong `recentMistakes` thành nhãn phương án chữ cái rõ nghĩa (`A: ...`, `C: ...`).
  - Nâng cấp cache signature `v2_` giúp tự động làm mới chẩn đoán cho các hồ sơ học viên cũ.

#### Tái Cấu Trúc Khoa Học Khu Vực Session Logs & Feedback — Triệt Tiêu Scroll Vô Tận — 2026-10-30

- **Vấn đề trước khi sửa**:
  - Toàn bộ danh sách buổi học (`myHistory`) được render phẳng trong một thẻ dài không giới hạn. Học viên học nhiều buổi qua các tháng phải cuộn chuột vô tận (infinite scroll) để tìm lại bài học cũ.
  - Không có phân cấp thời gian (tháng/năm), không có công cụ tìm kiếm, không lọc theo kỹ năng, và không hiển thị các chỉ số tổng quan.
- **Kiến trúc giải pháp mới (Month Accordion + KPI Bar + Search & Pagination)**:
  - **Thanh chỉ số tổng quan (KPI Strip)**: Hiển thị ngay trên đầu thẻ: tổng số buổi đã học, tổng thời lượng tích lũy (giờ), và trạng thái hoàn thành học phí (đã đóng đủ / số buổi chưa thanh toán).
  - **Băng công cụ tìm kiếm & bộ lọc**:
    - Ô tìm kiếm thời gian thực (`sessionLogSearch`) tra cứu tức thì theo ngày giờ, tên giảng viên, nội dung ghi chú, và kỹ năng.
    - Bộ nút lọc theo Tháng (`sessionLogMonth`): Tự động tổng hợp danh sách các tháng có buổi học kèm số lượng buổi (ví dụ `Tháng 10/2026 (8)`, `Tháng 09/2026 (10)`).
    - Bộ nút lọc theo Kỹ năng (`sessionLogSkill`): Lọc nhanh theo `Mock Test`, `Listening`, `Writing`...
  - **Accordion Nhóm Theo Tháng (Month Accordion)**:
    - Các buổi học được gom nhóm khoa học theo từng tháng với thanh header tinh gọn hiển thị số buổi, tổng giờ học và trạng thái học phí của tháng đó.
    - Tháng mới nhất tự động mở sẵn; các tháng cũ thu gọn thanh lịch và có thể bấm để đóng/mở linh hoạt (`sessionLogCollapsedMonths`).
  - **Phân trang giới hạn 6 buổi/trang (Pagination Guard)**:
    - Bọc danh sách buổi học hiển thị tối đa 6 buổi/trang (`sessionLogPage`), đảm bảo chiều cao giao diện luôn gọn gàng, không bao giờ xuất hiện thanh cuộn vô tận trên bất kỳ kích thước màn hình nào.
    - Thanh điều hướng phân trang hiển thị rõ ràng: `Hiển thị 1–6 trên X buổi`, nút [Trước] và [Sau].
  - **Thiết kế thẻ buổi học tinh gọn (Compact Session Card)**:
    - Tách biệt rõ ràng ngày giờ, giảng viên, thời lượng buổi học, huy hiệu học phí, hộp ghi chú tương phản và các chip kỹ năng nổi bật.

## 2026-10-28

### Fixed / Changed

#### Khắc Phục Lỗi Dẫn Chứng AI Cho Reading Matching Information & Matching Features — 2026-10-28

- **Cơ chế Answer-Bound Evidence Resolution (`R_MATCHING_INFO`, `R_MATCHING_FEATURES`)**:
  - *Nguyên nhân lỗi cũ*: Khi học viên chọn B và đáp án đúng là F, hệ thống quét mờ toàn bộ bài đọc 9.000 ký tự. Nếu Đoạn C chứa các từ khóa trùng lặp mạnh (như "class sizes", "Project STAR"), AI hoặc sentence ranker bị nhầm lẫn và trích dẫn dẫn chứng từ Đoạn C thay vì Đoạn F.
  - *Phân giải đoạn mục tiêu chính xác tuyệt đối*:
    - Bóc tách đáp án đúng chính thức (authoritative correct answer, ví dụ "F") ngay từ đầu qua `_parse_paragraph_label`.
    - Phân tách bài đọc Reading thành các đoạn văn được gán nhãn xác định (A, B, C, D, E, F...) qua `split_passage_into_labeled_paragraphs` (Backend) và `splitPassageParagraphs` (Frontend).
    - Ngữ cảnh chính gửi cho AI giải thích CHỈ LÀ Đoạn F (`matching_target_text`). Mô hình không được tiếp cận các đoạn văn khác để tìm kiếm mờ.
    - Đoạn học viên chọn sai (ví dụ Đoạn B) chỉ được gửi kèm riêng biệt dưới dạng `wrongChoiceContext` để AI giải thích lý do/bẫy vì sao học viên bị nhầm, không cho phép trích dẫn làm bằng chứng đúng.
  - *Hậu kiểm chứng thực Backend (Backend Verification & Rejection Guard)*:
    - Sau khi AI phản hồi, hệ thống kiểm tra `evidence.quote` có nằm trong Đoạn F hay không.
    - Nếu quote từ đoạn khác (hoặc bị hallucinate), backend lập tức loại bỏ quote sai và tái tạo quote chính xác nhất độc quyền từ Đoạn F qua `_find_best_sentence_in_paragraph`.
    - Trả về cấu trúc rõ ràng: `evidence: { paragraph: "F", location: "Đoạn F", quote: "..." }`.
  - *Hành vi định vị Frontend (`rvJumpToEvidence`)*:
    - Khi học viên click vào dẫn chứng, hàm `rvJumpToEvidence(quote, paragraphTarget)` sử dụng `rvFindParagraphBlock` để thu hẹp phạm vi tìm kiếm và highlight CHỈ TRONG Đoạn F. Tuyệt đối không nhảy sang Đoạn C.
    - Bảo toàn 100% tính năng riêng biệt của dạng bài `R_MATCHING_HEADINGS` (inline slot bar, heading catalog).
  - *Bộ kiểm thử hồi quy (`tests/test_matching_evidence_resolution.py`)*:
    - 5 unit tests kiểm tra toàn diện: bóc tách nhãn đoạn văn, phân tách HTML/text, bài thi thí sinh chọn B - đúng F không bao giờ trích C dù C trùng từ khóa, loại bỏ quote ngoại lai từ C của LLM, và bài test tương quan giấc ngủ D vs B.

#### Toàn Bộ Giải Thích AI Viết Bằng Tiếng Việt Tự Nhiên (Ngoại Trừ Dẫn Chứng Nguyên Văn) — 2026-10-28

- **Quy chuẩn ngôn ngữ giải thích AI xuyên suốt toàn hệ thống (`/api/ai_explain`, `/api/ai_review_chat`, `/api/review_copilot`)**:
  - *Yêu cầu cốt lõi*: 100% nội dung giải thích chi tiết (`detailedExplanation`), phân tích tên bẫy (`trapTitle`), lý do bẫy (`trapReason`), chiến thuật làm bài, và vị trí dẫn chứng (`location`) được tạo và hiển thị bằng **Tiếng Việt tự nhiên**, súc tích, mạch lạc, trực diện vào bản chất logic sư phạm, **bất kể ngôn ngữ giao diện web của học viên** (kể cả khi học viên đang chọn English UI).
  - *Bảo toàn dẫn chứng nguyên văn (Verbatim Evidence Preservation)*: Riêng trích đoạn dẫn chứng (`evidence.quote`) từ bài đọc hoặc transcript bài nghe và các từ/cụm từ trong bảng đối chiếu paraphrase (`questionTerm`, `passageTerm`) được giữ NGUYÊN VĂN tiếng Anh từ đề thi và nguồn bài đọc/bài nghe (tuyệt đối không dịch hoặc làm biến dạng).
- **Cập nhật Backend (`api/index.py`)**:
  - `/api/ai_explain`: Cố định `lang = "vi"` vô điều kiện; chuẩn hóa `sys_prompt` tiếng Việt sư phạm chuyên sâu IELTS 8.5+, loại bỏ hoàn toàn câu dẫn rườm rà; vá lỗi thiếu đóng ngoặc kép trong schema mẫu `evidence.quote`; tiêu đề nhãn khối nguồn và thông báo lỗi fallback chuẩn hóa bằng tiếng Việt tự nhiên.
  - `/api/ai_review_chat`: Cố định `lang = "vi"`, quy tắc trả lời 100% tiếng Việt tự nhiên cho Trợ lý AI và chỉ trích dẫn tiếng Anh nguyên văn trong dấu ngoặc kép.
  - `/api/review_copilot`: Quy định trả lời bằng tiếng Việt tự nhiên kèm trích dẫn nguyên văn tiếng Anh từ nguồn.
- **Cập nhật Frontend (`src/App.template.tsx`)**:
  - `handleAiExplain`: Cố định `langKey = "vi"` trong `cacheKey` (tránh phân mảnh hoặc nạp lại bộ nhớ đệm tiếng Anh cũ) và truyền `lang: "vi"` trong payload gọi `/api/ai_explain`.
  - `handleSendCopilotMessage`: Truyền `lang: "vi"` trong payload gọi `/api/ai_review_chat`.

#### Đồng Bộ Gộp Câu Trắc Nghiệm Đa Lựa Chọn (Choose TWO/THREE) Trên Navigator & Sửa Lỗi Chấm Gạch Oan Đáp Án Đúng — 2026-10-28

- **Gộp nhóm câu hỏi đa lựa chọn trên Question Navigator (Footer Palette & Top Matrix)**:
  - Bổ sung helper
vGetMergedSectionQuestions(questions) gộp các câu hỏi dạng CHOICE_MULTIPLE liên tiếp hoặc cùng nhóm
vGroup.isChoiceMultiple thành duy nhất 1 nút điều hướng đại diện dải câu (ví dụ 21-22).
  - Nút dải câu hiển thị đúng trạng thái chung: correct (khi trả lời đúng 100%), skipped (khi bỏ trống), hoặc wrong. Khi click vào nút, hệ thống cuộn mượt và highlight đúng thẻ câu hỏi của nhóm.

- **Khắc phục triệt để lỗi chấm sai & gạch oan đáp án đúng trong ô Slot (C̶ → A)**:
  - *Nguyên nhân*: Card câu hỏi 21-22 chỉ truyền câu 21 vào
vRenderInlineSlotBox và
vFormatDisplayAnswers. Do câu 21 có đáp án là A nhưng học viên chọn C cho câu 21 và E cho câu 22, hệ thống đối chiếu đơn lẻ C với A, kết luận C sai và gạch ngang C (C̶ → A), dù C là đáp án hoàn toàn chính xác.
  - *Khắc phục*:
vFormatDisplayAnswers tự động nhận diện group.isChoiceMultiple để đánh giá toàn diện dải câu hỏi qua getChoiceMultipleOutcome. Các lựa chọn đúng (như C) được hiển thị màu xanh lá nguyên vẹn không gạch ngang; các lựa chọn sai (như E) được hiển thị màu đỏ gạch ngang; sau mũi tên → là toàn bộ dải đáp án đúng (ví dụ C, E̶ → A, C).
  - Giao diện danh sách lựa chọn phân biệt rõ ràng 3 trạng thái: (Bạn chọn - Đúng) (xanh đậm), (Bạn chọn - Sai) (đỏ gạch chữ), và (Đáp án đúng) (xanh nhạt cho đáp án đúng bị bỏ sót).

- **Khắc phục ngữ cảnh phân tích AI cho nhóm câu hỏi gộp**:
  - handleAiExplain trong App.template.tsx gửi đầy đủ danh sách đáp án đúng (A và C) và toàn bộ lựa chọn của học viên (C và E) kèm tiền tố [Questions 21-22], giúp AI nhận diện chính xác học viên đã chọn đúng phương án nào và chỉ ra bẫy ở phương án sai còn lại.
  - Tiêu đề drawer hiển thị chính xác GIẢI THÍCH CHI TIẾT — CÂU 21-22.

## 2026-10-27

### Fixed / Changed

#### Khắc Phục Triệt Để BAD_MODEL Matching Headings, Đồng Bộ Trải Nghiệm Skeleton & Tối Ưu Hiệu Năng Exam Builder — 2026-10-27

- **Khắc phục tận gốc lỗi `BAD_MODEL` khi giải thích Matching Headings (`api/index.py`)**:
  - *Tách biệt phân loại mã lỗi HTTP*: Tách riêng lỗi HTTP 404 (thực sự là `BAD_MODEL`) khỏi HTTP 400 (`BAD_REQUEST` / `UNSUPPORTED_PARAMETER`). Tự động retry một lần duy nhất lược bỏ các tham số không tương thích (`thinkingConfig`, `response_format`, `responseMimeType`) trước khi báo lỗi.
  - *Cập nhật danh mục Model Gemini đang hoạt động*: Thay thế model bị nghẽn/timeout (`gemini-3.8-flash`) và model cũ (`gemini-2.5-flash`) bằng các model hoạt động ổn định và phản hồi siêu tốc: `gemini-3-flash-preview`, `gemini-3.5-flash`, `gemini-flash-latest`.
  - *Bảo vệ Router khi gặp `PROVIDER_TIMEOUT`*: Loại bỏ hiện tượng timeout đơn lẻ của một model làm ngắt toàn bộ router. Router ghi nhận model chậm và tiếp tục thử các model / provider kế tiếp cho đến khi hết hạn mức tổng thể.
  - *Thông báo lỗi thân thiện (`_friendly_err`)*: Chuẩn hóa toàn bộ thông báo lỗi trả về cho học viên bằng tiếng Việt/tiếng Anh rõ ràng, loại bỏ hoàn toàn các mã lỗi kỹ thuật như `BAD_MODEL` hay chuỗi stack trace thô.

- **Đồng bộ hiệu ứng Skeleton Loading cho toàn bộ trải nghiệm AI & Trợ lý AI (`REVIEW_QUIZ.txt`, `App.template.tsx`)**:
  - *Hàm dùng chung `rvRenderAiSkeleton`*: Tái sử dụng giao diện skeleton chuyên nghiệp (thanh loading shimmer mượt mà, spinner xoay, mô phỏng khối giải thích, dẫn chứng và bẫy) trên tất cả các điểm mở giải thích (ngăn kéo inline drawer của câu hỏi thường lẫn popover nổi của Matching Headings).
  - *Bảo vệ truy vấn chồng chéo (`activeExplainReqIdRef`)*: Áp dụng monotonic request ID guard để ngăn các phản hồi chậm của câu hỏi trước ghi đè lên câu hỏi đang xem.
  - *Trạng thái suy nghĩ & Thử lại cho "Trợ lý AI"*: Thay thế dòng chữ thô `"Đang trả lời..."` bằng bong bóng suy nghĩ có hiệu ứng sóng nhịp pulse tinh tế. Khi gặp lỗi, hiển thị card cảnh báo gọn gàng kèm nút "Thử lại" trực tiếp. Tự động cuộn hội thoại thông minh chỉ khi người dùng đang ở đáy khung chat.

- **Triệt tiêu hiện tượng đơ/giật lag (Freeze/Jank) trong Exam Builder (`App.template.tsx`, `EXAM_BUILDER.txt`)**:
  - *Xóa đề thi bằng Delta Tombstone (`__quizDeletedIds`)*: Khi xóa 1 hoặc nhiều đề thi, chỉ gửi mảng `__quizDeletedIds` tới `syncData` mà không gửi lại toàn bộ danh mục đề thi (`quizzes`). Kích hoạt nhánh xóa batch Firestore gọn gàng, giảm thiểu 100% thời gian serialize dữ liệu khổng lồ trên main thread.
  - *Bổ sung nút xóa đơn lẻ trên thẻ đề thi*: Bổ sung nút thùng rác trực tiếp trên mỗi thẻ đề thi kèm xác nhận thân thiện, không cần phải chọn checkbox và kéo thanh tác vụ hàng loạt.
  - *Không nghẽn luồng khi lưu bản nháp và tạo Transcript*: Bọc tác vụ lưu bản nháp `ielts_exam_draft` vào `requestIdleCallback` (fallback `setTimeout`) để không gây gián đoạn khi gõ phím. Cập nhật `handleTranscribe` đồng bộ qua `__quizUpserts: [updatedQuiz]` không làm serialize lại toàn bộ kho đề.

## 2026-10-26

### Fixed / Changed

#### Triệt Tiêu PROVIDER_TIMEOUT Khi Giải Thích Matching Headings & Tinh Gọn UI Review (Zero-Emoji & Auto-Trigger AI) — 2026-10-26

- **Khắc phục triệt để lỗi `PROVIDER_TIMEOUT` ở dạng bài Matching Headings (`DRAG_DROP_HEADING`)**:
  - *Client (`src/App.template.tsx` & `src/components_split/REVIEW_QUIZ.txt`)*:
    - Sửa lỗi ép kiểu `(q.options || []).map(...)` làm biến đổi các object `{ id, text }` của heading thành `"[object Object]"`. Chuẩn hóa `optStr` bằng `headingCatalog` thành chuỗi `i. Title | ii. Title`.
    - Tự động bóc tách chính xác duy nhất 1 đoạn văn mục tiêu (~500 ký tự) từ mốc `[HEADING_SLOT]` tương ứng với câu hỏi hiện tại, truyền qua `overrideContext.paragraphText` hoặc tự động cắt qua regex `SLOT_RE`, không còn gửi toàn bộ bài đọc dài hơn 15.000 ký tự chứa tag `[HEADING_SLOT]` thô lên API.
    - Định danh câu hỏi rõ ràng: `Paragraph X (Question Y): Choose the correct heading for Paragraph X`.
  - *Backend Fast-Path (`api/index.py`)*:
    - Xây dựng luồng xử lý siêu tốc cho `is_heading_task`: chỉ nạp đoạn văn mục tiêu `passage_for_ai[:3500]`, prompt tập trung vào ý chính đoạn và lý do loại trừ bẫy của học viên, `max_tokens=320`, không xuất bảng từ đồng nghĩa và không gọi LLM thẩm định lần 2.
    - Nâng thời gian chờ mỗi request từ 12s lên 18s; khi gặp timeout hoặc lỗi 5xx (`PROVIDER_UNAVAILABLE`), router tự động thử tiếp provider kế tiếp thay vì ngắt giữa chừng với `PROVIDER_TIMEOUT`.
- **Tự động kích hoạt giải thích AI (Auto-Trigger) khi click nút `[AI]`**:
  - Khi học viên bấm vào nút `[AI]` ở thanh Heading Slot trên cột bài đọc, hệ thống mở popover và **ngay lập tức** gọi `handleAiExplain`.
  - Hiển thị skeleton loading nhấp nháy chuyên nghiệp thay vì popover rỗng bắt bấm nút `"Tạo phân tích AI"` lần 2.
- **Loại bỏ thông báo thừa & Quy tắc Zero-Emoji trên toàn bộ giao diện Review**:
  - Xóa bỏ hoàn toàn hộp thông báo màu xanh dương thừa thãi trên cột phải (`"Kết quả từng đoạn và nút giải thích..."`). Cột phải chỉ giữ lại thẻ hướng dẫn và bảng tham chiếu `List of Headings` tinh gọn.
  - Loại bỏ triệt để các emoji Unicode (`📍`, `💡`, `✓`, `✗`), thay thế hoàn toàn bằng inline vector SVG chuẩn mực.

#### Cải Tiến Trải Nghiệm Xem Lại Bài Matching Headings & Tinh Chỉnh Bảng Từ Đồng Nghĩa AI (`REVIEW_QUIZ.txt`, `api/index.py`, `App.template.tsx`) — 2026-10-26

- **Chuyển Toàn Bộ Khối Review Matching Headings (`DRAG_DROP_HEADING`) Sang Cột Trái Bài Đọc**:
  - Bóc tách mã `[HEADING_SLOT]` kiên cố bằng regex đa thẻ (`(?:<(?:div|p)[^>]*>\s*)?(?:<(?:span|strong|b|em|i)[^>]*>\s*)*\[HEADING_SLOT\]...`), triệt tiêu 100% hiện tượng rò rỉ mã `[HEADING_SLOT]` ra văn bản bài đọc.
  - Hiển thị thanh Heading Bar tương tác trực tiếp phía trên mỗi đoạn văn (Paragraph A, B, C...):
    - Huy hiệu số thứ tự câu hỏi (`rv-qnum-badge`), nhãn tên đoạn (`Paragraph A`).
    - Trạng thái trả lời rõ ràng: gạch ngang đỏ nếu chọn sai (hoặc màu cam nếu bỏ trống), mũi tên trỏ tới đáp án đúng màu xanh lá.
    - Hàm chuẩn hóa `formatCleanHeadingLabel` loại bỏ triệt để tiền tố lặp thừa (`ii. B. The department...` -> `ii. The department...`).
    - Cụm micro-button thao tác nhanh đặt thẳng hàng: `[💡 Giáo viên]`, `[📍 Định vị]` và `[💡 AI]` (kèm đầy đủ icon bóng đèn SVG và chữ in đậm, không bị rớt dòng).
- **Đơn Giản Hóa Cột Phải Bài Thi Cho Dạng Nối Tiêu Đề**:
  - Loại bỏ hoàn toàn các thẻ card câu hỏi nối tiêu đề riêng lẻ gây choán chỗ ở cột phải.
  - Tinh gọn thành 1 thẻ duy nhất: **"List of Headings"** (danh mục tiêu đề) với các phương án đúng được tô nền xanh lá và gắn nhãn `✓ Đúng`. Kèm 1 dòng chỉ dẫn trực quan hướng dẫn học viên bấm nút giải thích trực tiếp tại từng đoạn bên cột bài đọc.
- **Cửa Sổ Giải Thích Nổi Tự Động Định Vị Thông Minh (Smart Auto-Flip Popover)**:
  - Thay thế việc chèn inline accordion làm xô lệch dòng bài đọc bằng popover nổi thông minh (`#rv-heading-popover`).
  - Tự động đo khoảng trống khả dụng (trên/dưới), auto-flip lật lên trên hoặc xuống dưới thanh heading bar để không bị che khuất. Kẹp biên ngang an toàn trong cột bài đọc.
  - Tự động đóng khi nhấn phím `Escape`, nhấp chuột ra ngoài (click outside) hoặc khi cuộn trang vượt quá tầm nhìn.
- **Bảo Vệ Văn Bản Bài Đọc Khỏi Ô Nhiễm Highlight ("Highlight Pollution")**:
  - Chặn đứng hàm `rvLocateQuestionEvidence` đối với `DRAG_DROP_HEADING`, ngăn việc lấy toàn bộ câu tiêu đề heading đem đi highlight tràn lan trong văn bản đoạn văn.
  - Bổ sung hàm riêng biệt `rvLocateHeadingEvidence`: chỉ highlight khi có câu trích dẫn chứng minh cụ thể từ AI hoặc Giáo viên; nếu không có, tự động cuộn mượt và nháy viền nhẹ (`rv-flash-ring`) tại thanh tiêu đề đoạn tương ứng.
- **Chuẩn Hóa Option B Cho Bảng Đối Chiếu Từ Đồng Nghĩa (Synonym/Paraphrase Table)**:
  - Dạng bài Matching Headings và Main Idea kiểm tra ý chính toàn đoạn văn chứ không kiểm tra từ vựng đơn lẻ -> Lược bỏ hoàn toàn `"1. ĐỐI CHIẾU TỪ ĐỒNG NGHĨA"` (cả phía backend Prompt lẫn frontend Render). Khối dẫn chứng được đổi thành `"Ý CHÍNH CỦA ĐOẠN & DẪN CHỨNG CỐT LÕI"`.
  - Đối với các câu hỏi chi tiết:
    - **Rule A (True Source Membership)**: Bắt buộc từ khóa câu hỏi phải thực sự xuất hiện trong đề bài/phương án, từ khóa dẫn chứng phải thực sự nằm trong bài đọc. Tự động đảo vị trí nếu AI trả ngược cột (`auto-swap`).
    - **Rule B (No Echoes)**: Loại trừ các cặp từ giống nhau hoặc trùng lặp >= 70% số từ (ví dụ `education` ⇄ `education`).
    - **Rule C (Graceful Auto-Hide)**: Nếu 0 cặp từ nào vượt qua kiểm duyệt, tự động ẩn Khối 1 và hiển thị khối dẫn chứng bắt đầu sạch sẽ bằng `"DẪN CHỨNG CHÍNH XÁC VÀ GIẢI THÍCH CHI TIẾT"`, không bao giờ hiển thị nhãn số `"2."` bơ vơ.

#### Tối Ưu Tốc Độ `/api/ai_explain` Xuống 1.0 – 2.2s & Caching Tức Thì < 50ms (Sub-2s Cold / <50ms Cached AI Explanations) — 2026-10-26

- **Triệt tiêu nhân đôi bài đọc & Siết gọn cửa sổ Transcript bài nghe**:
  - Trong `src/App.template.tsx` (`handleAiExplain`), trước đây `qPassage` bị đưa vào cả `context` lẫn `readingPassage`, làm phình to payload thêm hơn 15.000 ký tự không cần thiết. Đã tách bạch triệt để: đối với Reading, `context` chỉ chứa `groupContext` (bảng tóm tắt, biểu đồ, ghi chú câu hỏi), bài đọc chỉ gửi duy nhất 1 lần qua `readingPassage: stripTags(qPassage).slice(0, 9000)`.
  - Cửa sổ transcript bài nghe (`transcriptForQuestion`) được thu hẹp từ 23.000 ký tự xuống còn tối đa 6.500 ký tự tập trung quanh câu hỏi hiện tại, tự động bắt dính vào mốc thời gian `(` hoặc đầu dòng `\n` gần nhất.
  - Phía backend `api/index.py`: xây dựng khối `source_block` tinh gọn, loại bỏ hoàn toàn việc in lặp lại context và reading passage trong `user_prompt`.
- **Tái sử dụng kết nối HTTP Keep-Alive & Bẻ gãy vòng lặp Waterfall Fallback**:
  - Khởi tạo `requests.Session` với `HTTPAdapter(pool_connections=25, pool_maxsize=50)` dùng chung cho toàn bộ các lượt gọi OpenAI-compatible (Groq/Cerebras) và Google Gemini, loại bỏ 100-250ms độ trễ bắt tay TCP/TLS trên mỗi request.
  - Xử lý mã lỗi HTTP chuẩn xác và chuyển nhánh tức thì: ánh xạ lỗi HTTP 413 và 429 thành `RATE_LIMIT` (giúp thoát sớm khỏi key đã hết hạn mức thay vì tiếp tục thử tuần tự qua nhiều model); ánh xạ HTTP 400 và 404 thành `BAD_MODEL` (loại bỏ ngay lập tức model hỏng khỏi hàng đợi của mọi key trong router).
  - Giảm thời gian chờ mặc định `request_timeout` từ 55s xuống 12.0s; dọn sạch các model đã bị nhà cung cấp khai tử (`gemini-2.0-flash`, `gemini-2.5-flash`).
- **Prompt sư phạm tối giản & Giảm Token Output**:
  - Giảm `max_tokens` của lượt gọi LLM từ 500 xuống 380 tokens, `temperature=0.2`.
  - Quy tắc phân tích tinh gọn: chỉ tập trung (1) chứng minh vì sao đáp án đúng là chính xác và (2) phân tích căn nguyên vì sao lựa chọn của học sinh bị sai (hoặc chiến thuật nếu bỏ trống). Không phân tích lan man các lựa chọn mà học sinh không chọn.
- **Bộ nhớ đệm 2 tầng phía Client & In-Memory LRU Cache Server**:
  - Phía Backend: Khởi tạo bộ đệm in-memory `_AI_EXPLAIN_CACHE` đồng bộ luồng qua `threading.Lock()` (khóa SHA-256 từ `(lang, question, options, correct, student_ans, context[:1000], reading_passage[:1000], matching_target_label)`, tối đa 500 mục LRU). Các lượt gọi cùng câu hỏi phản hồi trong `< 5ms`.
  - Phía Client: Khởi tạo `aiExplainCacheRef` trong React ref kết hợp `sessionStorage` (khóa `${quizId}_${q.id}_${stuStr}_${langKey}`). Khi học viên click lại câu hỏi đã giải thích, giao diện hiển thị ngay lập tức trong `< 1ms` mà không tạo hiệu ứng chớp tắt loading.

#### Khắc Phục 5 Vấn Đề Production Then Chốt (5 Critical Production Hardening Fixes) — 2026-10-26

##### 1. Tối Ưu Tốc Độ `/api/ai_explain` Sau Khi Nâng Cấp Gemini 3.8 Flash (`api/index.py`)
- **Vô hiệu hóa Thinking Budget triệt để cho dòng Flash**: Cập nhật `_gemini_chat_once` và `_vertex_gemini_generate` để tự động set `thinkingConfig: {"thinkingBudget": 0}` cho tất cả các mô hình chứa `2.5`, `3.`, hoặc `flash`. Thêm cơ chế tự động thử lại 1 lần không kèm `thinkingConfig` nếu API trả mã HTTP 400.
- **Triệt tiêu lệnh gọi LLM đồng bộ lần 2**: Loại bỏ hoàn toàn lượt gọi LLM thứ 2 khi xác minh dẫn chứng reading. Thay bằng thuật toán tìm kiếm mờ (fuzzy substring 6+ từ) và bộ xếp hạng câu Python thuần (`_score_evidence`) phản hồi tức thì trong `< 1ms`.
- **Siết gọn Context & Token Budget**: Giới hạn trần `context` và `readingPassage` từ 24.000 xuống 12.000 ký tự; hạ `max_tokens` từ 1.000 xuống 500 (`timeout_s=25.0`). Bổ sung quy tắc sư phạm trọng tâm cho câu hỏi trắc nghiệm/nối: chỉ phân tích vì sao đáp án đúng là chính xác và vì sao lựa chọn của học viên bị sai, không phân tích lan man các lựa chọn học viên không chọn.

##### 2. Triệt Tiêu Đơ Giật UI & Tràn Bộ Nhớ Trong Exam Builder (`src/App.template.tsx`, `EXAM_BUILDER.txt`)
- **Tối ưu `RichTextEditor`**: Bọc component bằng `React.memo` và debounce sự kiện `onInput` 250ms qua `debounceTimerRef`, đồng thời flush cập nhật ngay lập tức khi `onBlur` hoặc kích hoạt các nút định dạng toolbar.
- **Bảo vệ lưu nháp an toàn `ielts_exam_draft`**: Bọc `localStorage.setItem` trong khối `try/catch`. Nếu gặp `QuotaExceededError`, tự động lược bỏ các chuỗi dữ liệu ảnh Base64 kích thước lớn trước khi lưu nháp, tránh làm sập ứng dụng. Tăng thời gian chờ debounce từ 2s lên 4s.
- **Tránh re-render toàn bộ cây component khi bấm Lưu**: Trong `handleForceSave`, chỉ cập nhật các trường metadata (`revision`, `updatedAt`) vào state `editingQuiz`, giữ nguyên con trỏ và vùng chọn của người dùng trong editor.
- **Chuyển dịch 100% sang Delta Upsert**: Thay thế các lệnh ghi đè danh mục `syncData({ quizzes: nx })` bằng `persistBulkQuizUpdates` và `syncData({ __quizUpserts: [...] })` (khi lưu Key đáp án hoặc tạo bản sao đề).

##### 3. Sửa Lỗi Thanh Tiến Trình Audio Đứng Yên Ở Chế Độ Luyện Tập (`src/components_split/ACTIVE_EXAM.txt`, `src/App.template.tsx`)
- **Chuẩn hóa điều kiện kiểm tra Practice Mode**: Đồng bộ thống nhất trên toàn codebase: `isPracticeListeningMode = isPracticeQuiz(activeExam) || (activeExam as any)?.audioMode === "practice"`.
- **Đồng bộ liên tục thời lượng `audioDur`**: Trong `publishAudioProgress` và `handleExamAudioPlaying`, tự động cập nhật `audioDur` từ `audioRef.current.duration` ngay khi có dữ liệu. Cho phép tua tiến/lùi qua MediaSession.
- **Khắc phục kẹp giá trị 0 trên thanh trượt**: Khi `audioDur` chưa sẵn sàng, tính toán `liveDur` và `effectiveMax` an toàn để không kẹp `safeCur` về 0, đảm bảo thanh trượt tua và nhãn thời gian phản hồi liên tục khi audio phát.

##### 4. Chống Hồi Sinh Gói Đề Thi Thật Đã Xóa & Xử Lý Hàng Đợi Đột Biến (`src/App.template.tsx`)
- **Bộ ghi nhớ Tombstone phía Client & Firestore**: Lưu trữ danh sách ID gói đề thi thật đã xóa vào `localStorage` (`ielts_deleted_real_exam_packages`). Khi xóa gói đề, phát sinh tombstone và đồng bộ marker `__realExamPackageDeletedIds`.
- **Hợp nhất Transactional trong `performSyncData`**: Merge mảng `realExamPackageTombstones` trên Firestore và loại trừ triệt để các package đã xóa khi hợp nhất danh sách.
- **Bộ lọc phòng vệ tại `applyWorkspaceSnapshot`**: Lọc bỏ các gói thi nằm trong tombstone trước khi nạp vào React state, ngăn chặn tình trạng gói đề cũ bị hồi sinh từ các snapshot trễ.
- **Circuit Breaker trong `flushPendingWorkspaceMutations`**: Tự động phát hiện và loại bỏ các mutation "độc" (bị lỗi retry >= 5 lần hoặc chứa mảng `quizzes` cồng kềnh lỗi thời), giải tỏa tắc nghẽn hàng đợi đồng bộ ngoại tuyến.

##### 5. Loại Bỏ Triệt Để Cơ Chế Khóa/Mở Khóa Đề Cũ (`isLocked`)
- **Gỡ bỏ `isLocked` khỏi dữ liệu**: Xóa thuộc tính `isLocked` khỏi interface `Quiz`, các hàm khởi tạo đề thi và hàm nhân bản `duplicateQuiz`.
- **Dọn dẹp giao diện Exam Builder**: Xóa bỏ các nút bấm Khóa/Mở khóa hàng loạt, xóa icon ổ khóa trên tiêu đề thẻ đề thi và nhãn trạng thái khóa.
- **Đơn giản hóa quyền truy cập ở Student Portal**: Gỡ bỏ kiểm tra `q.isLocked` trong logic hiển thị trạng thái đề thi của học viên.
- **Bảo toàn phòng thủ chống gian lận**: Giữ nguyên vẹn 100% cơ chế khóa cứng phiên làm bài khi phát hiện thi đồng thời trên thiết bị khác (`isLockedByOtherDevice`).

#### Tinh Gọn Khối Nhận Diện Điểm Yếu & Chuyển Sang Tab Tiến Độ Học (Weakness Analysis Bento & Sub-Tab Architecture) — 2026-10-26

- **Đặt tên giản dị, chuẩn mực sư phạm (Bỏ thuật ngữ AI khoa trương)**:
  - Thay thế tiêu đề cũ *"Error DNA & Weakness Diagnostic Engine / Chẩn đoán DNA Lỗi sai & Lỗ hổng Tư duy"* thành **"Nhận diện điểm yếu & Bẫy đề"** (`Weakness & Trap Analysis`).
  - Phụ đề gần gũi: *"Thống kê từ lịch sử làm bài để chỉ ra dạng bài và bẫy đề bạn hay mất điểm nhất."* (`Identified from your test history to highlight question types and traps where you lose points.`).
- **Tái thiết kế Bento Grid 2 Cột Đối Xứng (Anti-Scroll & Clean Visualization)**:
  - **Cột trái — Căn nguyên lỗi sai & Bẫy thường gặp**:
    - Thay thế 3 khối hộp to đùng dàn ngang cũ bằng 1 thanh **Segmented Bar 3 màu trực quan** (Indigo `#4338ca` Từ vựng | Amber `#d97706` Bẫy đề | Rose `#e11d48` Phạm vi) kèm 3 dòng số liệu tinh gọn.
    - Danh sách bẫy thường gặp (`Recurring Traps`) dạng thẻ card nhỏ gọn, có huy hiệu tần suất (`Tần suất cao` / `Thường gặp`).
  - **Cột phải — Dạng bài ưu tiên cải thiện & Lộ trình 7 ngày**:
    - Sắp xếp tự động các dạng bài theo thứ tự ưu tiên (dạng có tỷ lệ chính xác % thấp nhất đưa lên đầu) với thanh mini bar 4px tinh tế.
    - Kế hoạch hành động 7 ngày (`AI Action Plan`) chuyển thành khối collapsible accordion `[ + Xem lộ trình cải thiện 7 ngày từ AI ]`, học viên cần xem mới mở, không chiếm dụng không gian cố định.
- **Kiến trúc Sub-tab Tinh Gọn Trong Tab Tiến Độ (Progress Sub-tabs)**:
  - Chuyển toàn bộ khối phân tích điểm yếu ra khỏi Dashboard (giúp Dashboard quay về đúng vai trò Overview gọn gàng).
  - Tích hợp 2 Sub-tab dạng Pill Switcher ngay đầu trang Tiến độ:
    - **Năng lực & Điểm yếu** (`Performance & Weaknesses`): Biểu đồ Band điểm (`BandTrendChart`) đặt ngay trên, Bảng Nhận diện điểm yếu & Bẫy đề đặt ngay dưới -> học viên thấy ngay xu hướng điểm và căn nguyên mất điểm trong cùng 1 màn hình mà không cần cuộn trang.
    - **Tài liệu & Lịch sử lớp** (`Resources & History`): Chứa Drive tài liệu chia sẻ và Lịch sử buổi học lớp, tách biệt hoàn toàn để trang không bị kéo dài vô tận.

#### Tối Ưu Đáp Ứng & Chống Tràn Viền Thanh Điều Hướng Học Viên (Responsive Student Navbar) — 2026-10-26

- **Khắc phục triệt để lỗi tràn viền và mất nút Đăng xuất (Logout Button Clipping)**:
  - Khi học viên chuyển đổi ngôn ngữ (VI ⇄ EN), các nhãn tab tiếng Anh ("Vocabulary", "Progress", "Test Room",...) và chuỗi trạng thái dài hơn đã đẩy thanh điều hướng (`<nav>`) vượt quá 100vw trên các màn hình laptop phổ biến (1280px, 1366px hoặc 1920x1080 scaling 125%/150%), dẫn đến nút Đăng xuất (`Logout`) ở góc phải bị đẩy khỏi khung nhìn.
  - **Neo cố định cụm hành động bên phải (`flexShrink: 0`, `marginLeft: 'auto'`)**: Cụm trạng thái đồng bộ, đổi ngôn ngữ, chế độ tương phản và nút Đăng xuất luôn nằm gọn trong khung nhìn, không bao giờ bị cắt xén.
  - **Tự động thu gọn thông minh theo Breakpoint CSS chuẩn mực**:
    - Dưới `1440px`: Tự động ẩn chuỗi thời gian đăng nhập dài (`Last login: ...`) trên thanh navbar, chuyển hiển thị tinh tế dưới lời chào ở Student Masthead (`· Last login: ...`) để học viên vẫn theo dõi được phiên bảo mật mà không chiếm dụng không gian thanh điều hướng.
    - Dưới `1200px`: Thu gọn nhãn chữ của trạng thái đồng bộ (`TIME SYNCED` / `ĐÃ ĐỒNG BỘ`), chỉ giữ lại chấm tròn trạng thái tín hiệu xanh/vàng nhỏ gọn kèm tooltip giải thích.
    - Kẹp biên co giãn (`clamp(7px, 0.85vw, 13px)`) cho các nút tab và padding thanh điều hướng, bọc thanh tab với `flex: '1 1 auto'`, `minWidth: 0`, `overflowX: 'auto'` ẩn thanh cuộn để triệt tiêu mọi khả năng đẩy xô lệch giao diện.

## 2026-10-25

### Fixed / Changed

#### Giải Thích AI 3 Khối Sư Phạm & Giao Diện Review Chuẩn Mực (3-Block Structured AI Explanation) — 2026-10-25

- **Loại bỏ triệt để vấn đề rườm rà và ô nhiễm highlight ("Highlight Pollution")**:
  - Gỡ bỏ hoàn toàn nền vàng nâu xỉn cũ (`#FFFBEB` / `#FDE68A` / `#854D0E`), thay bằng thẻ card trắng hiện đại, viền sắc nét `#E2E8F0` và đường viền nhấn xanh cobalt học thuật `#2563EB`.
  - Triệt tiêu hoàn toàn tình trạng bôi vàng cả đoạn trích dẫn; dẫn chứng trích dẫn được làm nổi bật tinh tế bằng nền xanh nhạt `#EFF6FF` với đường viền mờ `#DBEAFE` và nhãn bấm định vị trực tiếp trong bài đọc / transcript (`nhấn để định vị trong bài`).
  - Cắt bỏ 100% câu dẫn meta sáo rỗng ("Câu hỏi yêu cầu thí sinh...", "The question tests ability to...") và triệt tiêu lỗi lặp lại 3 lần câu trích dẫn trong cùng một lời giải thích.
- **Cấu trúc 3 Khối Sư Phạm Chuẩn Mực & Chuẩn Hóa 100% SVG (Không Dùng Emoji Thô)**:
  - Loại bỏ hoàn toàn các ký tự emoji thô (`💡`, `🔄`, `⚠️`, `✓`), thay thế bằng bộ icon SVG chuẩn mực (Feather/Lucide style) đồng bộ hệ thống: icon bóng đèn học thuật xanh cobalt cho tiêu đề, icon xoay mượt mà cho nút "Phân tích lại", icon tam giác cảnh báo cho bẫy lỗi sai, icon la bàn chiến thuật cho câu bỏ trống và icon tích tròn cho câu làm đúng.
  - **Khối 1: ĐỐI CHIẾU TỪ ĐỒNG NGHĨA (Paraphrase Matching)**: Hiển thị trực quan từng cặp từ khóa đề bài ⇄ bài đọc/lời thoại dưới dạng chip tinh gọn (`Đề bài: "Similar results" ⇄ Bài đọc: "did not vary"`), hỗ trợ chú thích ngữ nghĩa.
  - **Khối 2: DẪN CHỨNG CHÍNH XÁC VÀ GIẢI THÍCH CHI TIẾT (Evidence & Detailed Explanation)**: Ghi rõ vị trí dẫn chứng (`- Đoạn E, dòng 7: "..."`), hỗ trợ click để cuộn định vị ngay lập tức, kèm dòng `- Giải thích chi tiết:` phân tích trực tiếp lý do logic vì sao dẫn chứng chứng minh đáp án đúng.
  - **Khối 3: PHÂN TÍCH THÍCH ỨNG THEO KẾT QUẢ THÍ SINH (Adaptive Trap Analysis)**:
    - *Nếu làm sai*: Thẻ cảnh báo đỏ nhạt `3. PHÂN TÍCH NGUYÊN DO CHỌN SAI` (`Bẫy phạm vi / Bẫy từ khóa: ...`).
    - *Nếu bỏ trống*: Thẻ chiến thuật xanh lá `3. NGUYÊN DO BỎ TRỐNG & CHIẾN THUẬT BẮT NHỊP` (`Chiến thuật bắt nhịp từ khóa: ...`).
    - *Nếu làm đúng*: Thẻ ghi chú `3. LƯU Ý BẪY TIỀM ẨN CẦN TRÁNH` (`Lưu ý bẫy tiềm ẩn: ...`).
- **Tối ưu Backend Endpoint `/api/ai_explain` & Cập Nhật Mô Hình Gemini 3.8 Flash**:
  - Khắc phục lỗi Google deprecate `gemini-2.5-flash` và `gemini-2.0-flash` (gây lỗi 404): nâng cấp pool mô hình sang `gemini-3.8-flash` và `gemini-3-flash-preview` tốc độ cao, khả dụng tức thì.
  - Gom 2 lần gọi AI tuần tự trước đây thành 1 lần gọi duy nhất với schema JSON có cấu trúc (`paraphrasePairs`, `evidence`: `{location, quote}`, `detailedExplanation`, `trapAnalysis`: `{trapTitle, trapReason}`), giảm 50% độ trễ (từ ~8s xuống ~3s).
  - Tự động kiểm chứng dẫn chứng nguyên văn với bài đọc (`evidence_passage`) và liên kết mốc thời gian bài nghe (`audio_evidence_segments`).
  - Hỗ trợ đầy đủ song ngữ (100% tiếng Việt khi `lang == 'vi'`, 100% tiếng Anh khi `lang == 'en'`).

## Các ghi chú không có ngày trong README gốc

### Added / Changed / Security

Các mô tả tính năng và ghi chú triển khai dưới đây được giữ nguyên nội dung lịch sử. Không suy ra ngày phát hành từ ngày ghi trong tên model, tiêu chuẩn chấm hay ví dụ. Mục Security và Managed Listening audio chứa tuyên bố đã khác source hiện tại; xem README mới trước khi triển khai.

#### Annotation and answer dragging

- Note/Highlight uses custom 64×64 SVG artwork in a compact IELTS-style context toolbar. Each annotation keeps its own ID, type, text offsets, creation time and note content. Two or more highlights paint their intersection pink with black text in all three contrast modes. Single highlights retain the current theme colour; highlights cover note colouring without deleting notes. “Delete Highlight” removes only the top annotation, revealing any underlying highlight/note.
- All interactive answer banks share a move cursor, blue hover/target border, isolated drag preview and faded source during dragging. Per the latest requested behaviour, non-reusable options disappear **only after a valid placement**, and return when dragged back to their bank. Cancellation leaves assignments intact. Used answers can move between gaps in their own question group; replacement returns the displaced answer to the bank. Reusable-answer banks remain reusable; Review remains read-only.
- Sentence-ending slots share a width measured from every option's rendered text (minimum 394px, capped by the content column). Empty and filled slots keep the same width and reserved height; narrow layouts wrap full answers without clipping.

#### Writing test room

Writing instructions, student responses and corrected essays are left aligned. Part navigation and the splitter follow the Reading/Listening test controls. Review and grading show each task's instruction, prompt and chart/visual before the response.

Trong không gian chấm và review Writing (Manuscript Editorial Desk):
- Chấm điểm 4 tiêu chí IELTS chuẩn (Task Achievement / Response, Coherence & Cohesion, Lexical Resource, Grammatical Range & Accuracy) kèm mô tả Public Band Descriptors và 3 trọng tâm cải thiện (Bottlenecks).
- Hệ thống thẻ trôi thông minh (`FloatingCardPortal`): Toàn bộ thẻ chú thích (Hover Card) và bảng soạn thảo (Selection Pill & Composer) được gắn vào `document.body` với định vị thích ứng tự động lật (`Smart Vertical Auto-Flip`), mũi tên định hướng và kẹp biên an toàn, triệt tiêu hoàn toàn hiện tượng rung giật giao diện (jitter loop).
- Cầu nối chống rung chuột (`Debounced Hover-Intent Bridge` 60ms/150ms) kết hợp thuật toán bắt đúng dòng văn bản bị ngắt (`getTargetClientLineRect`), cho phép học sinh rê chuột xem giải thích lỗi và xem gợi ý Band 8+ (xuất hồ sơ đầy đủ qua Dossier PDF).
- Trợ lý AI Selection Critique & Chấm tự động toàn bài: Bộ định tuyến suy luận chuyên dụng (`_writing_eval_chat`) ưu tiên các mô hình mạnh nhất (Tier 1: Google Gemini 2.5 Pro / Flash đa phương tiện với thinking budget 2048; Tier 2: Groq 120B reasoning; Tier 3: Cerebras 120B reasoning). Tự động nạp và nhận diện biểu đồ Task 1 qua `image_part` Base64. Cung cấp endpoint chuyên dụng `/api/ai_critique` với cơ chế retry 3 cấp độ tự động fallback khi gặp lỗi JSON mode (`json_validate_failed`), bóc tách regex an toàn, chuẩn hóa trường `replacement` / `comment` / `criterion` / `category`, và khắc phục triệt để lỗi HTTP/2 `res.statusText` rỗng khi hiển thị lỗi frontend. Hỗ trợ tự động lưu bản nháp (`autoSave=true`) ngay khi click.
- Hiệu chuẩn Chống Giảm Điểm Oan (Anti-Band Deflation Protocol): Tuân thủ nghiêm ngặt thang chấm chính thức IELTS May 2023, triệt tiêu thiên kiến neo điểm 6.0 (Schema Anchoring Bias), đánh giá 4 tiêu chí độc lập trước khi gắn lỗi, phân định chuẩn mực giữa `error` thực sự và `upgrade`/`praise`, bảo đảm các bài luận Band 7.5–8.5 không bị dìm điểm vô lý. Áp dụng quy tắc làm tròn điểm IELTS chính thức (`< 0.25 -> 0.0`, `>= 0.25 & < 0.75 -> 0.5`, `>= 0.75 -> 1.0`).
- Xuất tài liệu học thuật PDF vector (Academic Assessment Dossier): Động cơ in vector chuẩn in ấn (Print-to-PDF) qua hidden iframe, tài liệu sắc nét ở mọi độ phân giải, tự động trích xuất và nhúng biểu đồ Task 1 trực tiếp qua backend proxy `/api/image_base64` và thẻ `<img>` không bị chặn CORS browser (`referrerpolicy="no-referrer"`), 4 cột tiêu chí nằm ngang, đánh số chú thích `[1]`, `[2]` đồng bộ với bảng đối chiếu sửa lỗi chi tiết (.pdf-no-break), bản sửa hoàn chỉnh và bài mẫu Band 8+.
- Tính điểm Overall Band thông minh cho bài thi đơn task / chấm 1 task: Hiển thị chính xác điểm của task đã chấm (không bị chia sai thành Band 2 khi Task 2 chưa chấm), hỗ trợ publish bài làm đơn task hoặc bài chấm từng phần.
- Công nghệ phân đoạn văn bản bảo toàn 100% (Lossless Segmentation Engine): Khắc phục triệt để hiện tượng cắt cụt chữ hoặc rớt mệnh đề khi highlight/diff trên cả giao diện Web và PDF.

Writing uses a dedicated two-part IELTS workspace. Part 1 and Part 2 share one timer and one attempt, while each answer is autosaved independently. The test room uses the same renderer for Preview and student runtime, supports the existing highlight/note tools on prompts, and renders optional Part 1 media beneath its prompt.

Test-room media URLs support PNG, JPEG, WebP, GIF and SVG, including Firebase Storage links with `?alt=media&token=...` query strings and CDN URLs. The HTML formatting engine strictly preserves all query strings (preventing 403 Forbidden errors from truncated tokens), enforces `referrerpolicy="no-referrer"` and `loading="lazy"` across all rendered `<img>` elements (bypassing third-party hotlinking protections), and automatically normalizes Google Drive view/share URLs into direct image streams (`drive.google.com/uc?export=view&id=...`). The DOMPurify sanitizer whitelist explicitly permits `referrerpolicy` and `loading`. Remote SVG is rendered through normal `<img>` tags, not injected as inline SVG.

#### Public release additions

- Writing is a first-class test type with Task 1/Task 2, attempt autosave, four-criterion grading, corrected versions, anchored comments, draft, and teacher-controlled publish.
- High-Intelligence Writing AI Evaluation Engine: Multi-tier fallback routing (Gemini 2.5 Pro/Flash thinking with Task 1 multimodal chart grounding -> Groq 120B reasoning -> Cerebras 120B reasoning) calibrated against official IELTS May 2023 public descriptors to eliminate Band deflation on high-performing essays.
- Flow-chart completion unwraps DOCX paragraph containers before splitting the original marker into inline text/gap/text segments, so slots stay at their authored position. Compact left-aligned step boxes and embedded SVG connector arrows are shared by Preview, Test Room, and Review. Matching Sentence Ending uses left-aligned prompts, fixed-width row gaps, move-style drag labels, and restores an answer to its bank when it is returned from a gap.
- The Student Portal is redesigned under the Manuscript Editorial design system: sticky navbar with segmented desktop tabs, dismissible teacher message callouts, intelligent OS Coins formatting, a 4-column overview ledger with a two-column study desk, spaced skill filters in Test Room, unlimited practice attempts handling (`Attempts: X (Unlimited)` with lockout prevention), 16 rotating daily Band 7.5+ academic expressions with 1-click notebook addition, and chronological progress charts with skill-based filtering.
- Teachers configure a shared consumable/permanent gift catalog and reward mechanisms. New ledger operations capture a gift/price snapshot so history remains meaningful after a catalog edit.
- Batch DOCX import accepts up to 20 Reading, Listening, Writing, or Integrated files. Exam Builder reviews every file and adds only the teacher-confirmed valid subset in one catalog write; Quest keeps its ordered-chain confirmation flow.
- Complete Bilingual (EN / VI) Localization Parity: Reactive `tx(vi, en)` engine throughout all teacher and student surfaces (Writing Feedback desk, selection composer, X-Ray telemetry bar, criteria scores, Academic Assessment PDF Dossier, Student Portal, Exam Builder, Live Arena, and Active Exam room). Eliminates hardcoded Vietnamese text leaks when switched to English mode.
- Multi-Paragraph `[EXPLANATION]` Support: Preservation of `\n\n` paragraph breaks across question-level explanations and supplement DOCX files without line flattening or leakage into question text. Review quiz renders distinct, beautifully spaced `<p>` paragraphs.
- External Diagram Labelling (Official Computer-Delivered IELTS Layout): Map, plan, and diagram questions with external blanks or drag cards render as a responsive side-by-side layout: clean diagram on the left without zoom/placeholder container; clean question labels without bracketed markers on the right; inline dashed dropzones displaying bold question numbers when empty and styled blue option pills when filled; inline bookmark button; and a bottom flex-wrap draggable option bank with letter prefixes and no container box. Includes graceful parser fallback for `[MAP_DRAG]` without slots and `[DIAGRAM_LABEL]` without boxes.
- Click-to-Zoom Lightbox Modal (Writing Task 1 Exclusive): Full-screen centered modal via `createPortal` with backdrop blur, SVG close button, and Esc listener strictly for Writing Task 1 charts in teacher evaluation and student review.
- Listening Range Timestamps & Interactive Transcript Navigation: Full support for both single timestamps (`[mm:ss]`) and range timestamps (`[mm:ss - mm:ss]`) with Word dash tolerances (`-`, `–`, `—`, `−`, `~`, `to`). Interactive inline badges in teacher explanations and Why modal footer seek audio to start seconds and locate evidence in transcript via multi-node TreeWalker with paragraph-level fallback.
- GCP Credit Integration & Scale-to-Zero Cloud Run Deployment:
  - Zero-dependency OAuth2 access token generation using existing `FIREBASE_SERVICE_ACCOUNT_JSON` with memory token caching and 5-minute pre-expiry refresh.
  - Daily request circuit breaker (`GCP_DAILY_REQUEST_CAP=800`) with UTC reset to prevent runaway billing spikes, automatically falling back to free API key pool (`GEMINI_API_KEY`, `GROQ_API_KEY`, `CEREBRAS_API_KEY`).
  - Tier 0 Primary Vertex AI routing: `gemini-2.5-pro` (`thinking_budget=4096`, `temperature=0.1`) for high-precision Writing evaluation and Task 1 multimodal chart verification, and `gemini-2.5-flash` for high-quota AI explanations without free-tier 429 rate limits.
  - Large audio transcription pipeline supporting external URLs up to 384 MB streamed in 64 KB chunks, stripped of video/subtitles/cover-art (`-vn -sn -dn -map 0:a:0 -ac 1 -ar 16000 -c:a libmp3lame -b:a 48k`), transcribed in parallel with Groq Whisper and Vertex AI `gemini-2.5-flash` timestamp fallback `(mm:ss - mm:ss)`.
  - AI Exam Scanner (`POST /api/scan_exam_page`): Ingest 1–5 photographed/scanned exam pages (PNG/JPG/WEBP) or PDF files via Cloud Vision `DOCUMENT_TEXT_DETECTION` OCR + Vertex AI `gemini-2.5-pro` structured into DOCX Formatter Playbook syntax and compiled into tests in Exam Builder via bilingual `tx("Quét ảnh/PDF đề (AI)", "Scan Exam Image/PDF (AI)")` button.
  - Edge CDN caching headers: `Cache-Control: public, max-age=31536000, s-maxage=31536000, immutable` and `Accept-Ranges: bytes` across `/api/audio/...`, `/api/exam-media/...`, and Firebase Storage audio uploads for permanent caching and instant seek performance.
  - Cloud Run Scale-to-Zero deployment configuration: `Dockerfile`, `.dockerignore`, `deploy_cloud_run.sh` targeting `asia-southeast1` with `--min-instances=0`, `--max-instances=4`, `--cpu=2`, `--memory=2Gi`, `--timeout=900`, `--concurrency=40`, `--cpu-throttling` ensuring $0 idle cost.
- 4 High-Impact AI Pedagogical Features:
  - 100% Automatic Error DNA & Weakness Diagnostic Engine: Auto-runs on app load or exam submission without button clicks. Computes 0ms deterministic breakdown by 8 canonical IELTS question types (`CANONICAL_IELTS_TYPES`) and diagnoses cognitive vulnerabilities (`POST /api/analyze_error_dna`) via Vertex AI into Lexical Gap %, Distractor Trap %, Scope Misread % (summing to 100%), recurring traps with severity ratings, and 7-day action plans rendered in both Student Portal and Teacher Students View.
  - Distractor Deconstructor 2.0 & Streamlined Why (AI): Upgrades `/api/ai_explain` and review view with clean bento cards: concise trap diagnosis badge, compact horizontal paraphrase comparison chips (eliminating oversized empty tables), and strictly deterministic option distractor elimination tags (`CORRECT` / `ELIMINATE` / `YOUR CHOICE · ELIMINATE`). Features automatic option prefix deduplication (stripping redundant `A. A.`), multi-tier correctness matching supporting index, letter, text, array, and TFNG formats, comprehensive transcript fallback chains across Listening parts with zero false "No Audio" complaints, and pedagogical strategy guidance for unanswered questions.
  - Independent 1-on-1 IELTS AI Master Tutor: Floating dockable copilot with full conversational freedom (not restricted to a single question). Powered by omniscient test context (`POST /api/review_copilot`) to analyze the full exam or pinpoint any question mentioned in chat. Features clean markdown hierarchy (headings, bullet points, preserved bold styling), smart evidence buttons filtered strictly to authentic passage/transcript citations, synchronized audio timestamp pills (`[mm:ss]`), scroll trap prevention during audio playback, window expand/collapse (425px -> 680px), online beacon indicator, and silky smooth spring animations.
  - Writing Brainstorm & Outline Sandbox: Controlled by teacher practice toggle `allowWritingSandbox` in Exam Builder (disabled in Real Exam mode). Provides collapsible drawer in Active Exam with Tab 1 for critical perspectives & C1/C2 academic collocations, and Tab 2 for outline logic & coherence evaluation (`POST /api/writing_sandbox_coach`). Featuring unlocked vertical scrolling (`overflowY: 'auto'`, `minHeight: 0`, and `flexShrink: 0` on response `<textarea>`), ergonomic single-row header bar with compact max-height scrollable card body (`34vh`), and 100% natural Band 8.5+ Academic English output (eliminating unnatural translation leaks). Sticky part switcher buttons (`←` / `→`) ensure smooth navigation without blocking text areas.
- Hierarchical URL Routing Engine (Đồng Bộ URL Đa Tầng Không Phụ Thuộc Thư Viện Ngoài):
  - Ánh xạ 2 chiều thời gian thực giữa trạng thái ứng dụng React và URL trình duyệt qua HTML5 History API (`pushState`, `popstate`), tương thích hoàn toàn với SPA rewrite của Vercel (`vercel.json`) và Service Worker (`public/sw.js`).
  - Hỗ trợ deep linking, chia sẻ link trực tiếp và điều hướng Back/Forward tự nhiên cho mọi phân hệ: Auth (`/login`), Hệ thống (`/seb-guide`), Phòng thi (`/exam/:quizId`, `/exam/:quizId/real-mock`), Xem lại bài thi (`/exam/review/:resultId`, `/exam/writing-feedback/:resultId`), Bàn chấm giáo viên (`/teacher/grading/:resultId`), Bàn học học sinh (`/student/dashboard`, `/student/exams`, `/student/quests`, `/student/vocab`, `/student/rewards`, `/student/progress`), và Bàn làm việc giáo viên (`/teacher/dashboard`, `/teacher/exams`, `/teacher/exams/:quizId`, `/teacher/students`, `/teacher/students/:studentId`, `/teacher/classes`, `/teacher/arena`, `/teacher/finances`, `/teacher/drive`, `/teacher/quests`, `/teacher/academics`, `/teacher/history`).
- Auto-Group VOL Series & Extra Practice Tests in Student Portal Exam Room:
  - Zero manual tagging or data migration: Automatically detects VOL collections (e.g. VOL 6, VOL 7, VOL 8, VOL 9, VOL 10, and VOL W for Writing tests `W-1`, `W-2`, etc.) dynamically from `quiz.folder` and `quiz.title`.
  - Interactive VOL Pill Selector: Horizontal scrollable pill bar displaying each VOL series, test completion counters (`X/Y đề`), success indicators for completed VOLs, and an 'All Volumes' stacked view.
  - Dedicated Extra Practice Section: Cleanly isolates non-VOL quizzes into a distinct section beneath the VOL series grouped by folder or general practice.
  - Natural Numeric Sorting: Ensures natural ascending test sequence (e.g., Test 1 -> Test 2 -> ... -> Test 10) avoiding naive alphabetical sort traps.
  - Results & Review VOL Badges: Adds compact, color-coded VOL badges next to `quizTitle` in the Results tab for rapid historical recognition.
- Zero-Latency Instant Audio Playback Engine for Listening Exams:
  - Hoisted persistent `<audio ref={audioRef}>` portal (`createPortal(..., document.body)`) keeping audio elements and buffered frames permanently alive across `pendingExamState`, `realExamInstructionGate`, and `activeExam`.
  - Dynamic `<link rel="preconnect">` and `<link rel="dns-prefetch">` injection for audio origin hosts to minimize DNS resolution and TCP handshake latency.
  - Active audio readiness telemetry (`isAudioReadyToPlay`) requiring sufficient playable frames (`readyState >= 3` or buffered duration >= 5s) before enabling test start.
  - User-gesture audio pipeline priming in `PENDING_EXAM` and Real Exam Gate to unlock browser autoplay restrictions in advance.
  - Instantaneous playback (<50ms) in `requestManagedAudioPlayback` with non-blocking touch audio warm and zero visual lag overlay dismissal.
- Listening Two-Column Matching & Flow-Chart Drag Optimization:
  - Automatic routing of Listening `MATCHING` questions to the official IELTS 2-column drag-and-drop interface (`idp-match2`) without rendering Reading radio matrices.
  - Multi-condition option reuse engine (`reuseTags`) preserving options in the drag bank when instructions allow ("more than once"), when answer keys contain duplicate selections, or when configured via `allowOptionReuse` / `[REUSE_OPTIONS]`.
  - Dropzone question number preservation (`data-placeholder`) ensuring empty or cleared slots never lose their prompt numbers upon DOM restoration.
  - Flow-Chart Drag-and-Drop 100% CBT Parity: Global CSS display inline override preventing dropzone line breaks, chart title and unnumbered step preservation (`flowTitle`, `flowSteps`) with backward-compatible extraction, uniform boxed node styling with centered heading, seamless inline dropzones (100px min-width, 28px height, 1px dashed border), solid black connector arrows, and right-hand word bank cleanly top-aligned with the flowchart.
- Map Labelling Onto Map (`MAP_DRAG`) Firebase Storage & SVG Dimension Stabilization:
  - Full URL parameter preservation: Patched `url_re` in DOCX parser avoiding truncation of filenames with parentheses (e.g. `campus%20(2).svg?alt=media&token=...`) and HTML entity unescaping (`&amp;` -> `&`).
  - Auto-generated default slots (`x: 50.0`, `y: 18.0 + idx * step`, `width: 16.0`, `height: 7.0`) ensuring questions are never dropped when `[SLOTS]` is omitted.
  - Universal media resolvers (`normalizeExternalMediaUrl`, `resolveQuestionMapUrl`) and cross-field synchronization (`mapImageUrl` / `groupImageUrl` / `diagramImageUrl`).
  - Elimination of SVG 0x0 collapse across Exam Builder, Active Exam, and Review Quiz via container and image width/height constraints with `referrerPolicy="no-referrer"`.

##### Retention cron

`vercel.json` invokes `/api/maintenance/cleanup_attempts` at 03:00 daily. It removes ordinary attempts 30 days after `submittedAt`, expired Writing drafts, and Writing attempts only 30 days after grading has been published.

The endpoint is server-only. Before deploy, configure these Vercel environment variables:

| Variable | Purpose |
| --- | --- |
| `FIREBASE_SERVICE_ACCOUNT_JSON` | Firebase Admin service-account JSON used by the maintenance job |
| `CRON_SECRET` | Bearer secret required by the Vercel Cron request |

If either server dependency is unavailable, the job returns an error and deletes nothing. Install Python dependencies with:

```powershell
python -m pip install -r requirements.txt uvicorn
```

IELTS OS là nền tảng quản lý học tập và thi IELTS trên máy tính dành cho giáo viên và học sinh. Hệ thống gom quy trình tạo đề, nhập đề từ DOCX, tổ chức bài thi, chấm và review, quản lý lớp học, từ vựng, nhiệm vụ học tập và kỳ thi thật vào một ứng dụng web.

- Production: <https://ielts-os-sandy.vercel.app>
- Frontend: React 19, TypeScript, Vite
- Backend: FastAPI chạy qua Vercel Functions
- Dữ liệu và đăng nhập: Firebase Authentication, Firestore, Firebase Storage
- PWA: service worker và manifest để cài đặt ứng dụng, hỗ trợ mạng chập chờn

#### Chức năng chính

##### Phòng thi IELTS

- Listening, Reading và Integrated với giao diện mô phỏng bài thi máy tính.
- Timer, điều hướng theo part/passage/câu hỏi, đánh dấu câu, note, highlight, gạch lựa chọn và scratchpad.
- Split view Reading có splitter điều chỉnh độ rộng hai cột.
- Các dạng câu hỏi: Choice, Multiple Choice, Blank, Short Answer, Matching, Matching Headings, Drag and Drop, Map Drag và Diagram Label.
- Matching một hoặc hai cột, option bank co theo nội dung, slot cố định và kéo thả không làm đổi cỡ chữ; card kéo và drag preview được canh cùng độ dày với slot; đáp án Matching Features được chuẩn hóa whitespace/ký tự vô hình khi lưu, chấm và xuất Excel; title và option dùng chung highlight/note persistence.
- Diagram hỗ trợ ảnh nền, box, overlay và text box.
- Listening strict mode tự bảo vệ luồng audio, tiếp tục phát sau gián đoạn tạm thời và không cho tua trái phép. Khi màn hình hướng dẫn của bài Listening đang mở, app chỉ prewarm một Range 256 KB của đúng audio hiện tại; không autoplay, không khởi động timer và tự bỏ qua Data Saver/2G.
- Kiểm soát fullscreen, focus, vi phạm rời màn hình và trạng thái nộp bài.
- Giao diện responsive cho desktop và thiết bị di động.

##### Kỳ thi thật

- Gói thi LR hoặc LRW, làm bài đúng thứ tự do giáo viên cấu hình.
- Passcode, đối tượng học sinh, lịch mở/đóng, số lần làm và trạng thái hoàn thành.
- Test taker ID, pre-test checks, màn tổng hợp và bottom bar riêng có nhận diện IELTS OS tinh gọn ở góc trái, nhất quán cả khi vào luồng làm bài.
- Video hướng dẫn Listening/Reading/Writing bắt buộc xem hết trước khi xác nhận vào bài. Writing dùng bản 60 giây được quản lý tập trung, không cấu hình link riêng trong từng đề.
- Video được phục vụ từ static CDN của chính bản deploy, cache dài hạn và preload video của bài kế tiếp ngay tại màn tổng hợp. Listening/Reading dùng MP4 H.264 720p/30fps tương thích Chromium để video không treo ở màn hình tải.
- Yêu cầu trở lại fullscreen trước khi tiếp tục nếu thí sinh thoát toàn màn hình.

##### Exam Builder và Quản lý Đề thi (File Manager)

- Giao diện thư viện đề thi thiết kế theo chuẩn Manuscript/Editorial: bố cục giấy ấm, font serif Fraunces, viền hairline 1px và bảng màu tối giản không gây mỏi mắt.
- Hệ thống quản lý thư mục chuẩn desktop file manager: hỗ trợ thư mục trống bền vững (lưu trữ độc lập qua `examFolders` và đồng bộ Firestore mà không cần tạo quiz nháp rác).
- Kéo thả trực quan (Drag-and-Drop): hỗ trợ kéo đề thi hoặc thư mục thả trực tiếp vào các thẻ thư mục con hoặc thả vào bất kỳ mắt xích nào trên thanh breadcrumb để di chuyển tức thì.
- Thao tác thư mục đầy đủ qua Modal tương tác: Tạo mới, Đổi tên, Di chuyển theo cây thư mục trực quan và Xóa thư mục an toàn (tự động chuyển đề con về thư mục cha).
- Đồng bộ Real-Time Đa thiết bị & Triệt tiêu giật cục (Zero-Jitter Sync): Tự động khử snapshot cũ khi có write in-flight, cửa sổ ổn định sau ghi 1400ms và bảo vệ focus window 2500ms; giải quyết xung đột bằng revision/updatedAt và cơ chế bia mộ (tombstones) cho lịch sử, lịch học, giao dịch và thư mục, đảm bảo không bao giờ bị mất đề (0 exams trên F5) hay nhảy giật 2 giây khi thao tác trên nhiều tab/thiết bị.
- Thanh công cụ thao tác hàng loạt (Bulk Command Bar): chọn nhanh theo thư mục, chuyển chế độ Exam/Practice, Publish/Unpublish/Publish ready, di chuyển hàng loạt đến thư mục đích, khóa/mở khóa và xóa an toàn.
- Bộ lọc và sắp xếp nâng cao: lọc đề theo kỹ năng (Listening, Reading, Writing, Integrated), sắp xếp theo tiêu đề (A-Z), thời gian tạo (Mới nhất) hoặc số lượng câu hỏi, kèm tìm kiếm real-time.
- Cấu hình đề: thời gian, số lần làm, lịch thi, passcode, học sinh mục tiêu, audio, passage, transcript, hình ảnh và đáp án.
- Import đề Reading/Listening/Writing/Integrated từ DOCX bằng parser FastAPI; nút DOCX của Exam Builder nhận tối đa 20 file, hiển thị review từng file và chỉ lưu các file hợp lệ sau nút xác nhận.
- Import bổ sung passage hoặc explanations vào đề có sẵn.
- Manual explanation hỗ trợ evidence quote và timestamp Listening để review đúng đoạn audio.
- Quy chuẩn DOCX đầy đủ nằm trong [DOCX_FORMATTER_PLAYBOOK.md](DOCX_FORMATTER_PLAYBOOK.md).

##### Review và AI

- Chấm điểm, band score, đáp án, bài làm học sinh và feedback giáo viên.
- **Bàn làm việc Chấm & Review Writing (Writing Manuscript Editorial Desk)**: Không gian làm việc 2 cột chuẩn biên tập học thuật với điều hướng Task 1 & Task 2, ngăn kéo xem đề/biểu đồ linh hoạt, 4 chế độ đọc (Bản gốc có chú thích, Inline Track Changes Diff, Bản sửa hoàn chỉnh, và Bài mẫu Band 8+).
- **Hệ thống Chú thích & Tương tác thông minh**: Hover popover card có 120ms bridge hiển thị 4 tiêu chí (TA/TR, CC, LR, GRA), phân loại lỗi (Lỗi sai, Chưa tự nhiên, Nâng cấp Band 7.5-8.5), đề xuất thay thế, gợi ý Band 8+; trình soạn chú thích 2 giai đoạn (`Selection Pill` & `Composer`) kèm gắn nhanh tag lỗi cho giáo viên.
- **Thanh X-Ray & Radar lặp từ**: Theo dõi số từ (badge đạt/thiếu từ), số đoạn, số câu, mật độ từ trung bình, và radar tự động phát hiện các từ lặp lại từ 3 lần trở lên.
- **AI Co-Pilot chấm nháp Writing**: Tích hợp `/api/ai_feedback` sinh bảng điểm 4 tiêu chí chuẩn IELTS 9-band, 3 trọng tâm khắc phục (bottlenecks), các điểm sáng, 6-10 chú thích chuẩn vị trí văn bản, bản sửa sạch và bài mẫu Band 8.5 cho giáo viên kiểm duyệt và áp dụng trong 1 click.
- **Xuất Dossier PDF chuẩn học thuật**: Xuất file PDF/in ấn chuyên nghiệp gồm bảng điểm, ma trận tiêu chí, kế hoạch hành động, bài viết đánh số chú thích số mũ và bảng đối chiếu chi tiết sửa lỗi.
- **Academic Review Workbench (Reading, Listening & Integrated)**: Giao diện sửa bài chuyên sâu với tab `Tổng quan` (Error DNA, thống kê theo dạng bài & Part/Passage) và các tab chi tiết 2 cột. Bảo toàn đầy đủ bảng biểu HTML (`<table>`), tiêu đề/hướng dẫn nhóm câu (`Questions X–Y` & instructions), bảng chú thích `List of Options / Legend` cho Matching Features / Sentence Endings / Column Drag, trình hiển thị giải thích hỗ trợ Markdown (`**bold**`, `*italic*`, `"clickable quotes"`, `[MM:SS]`), chế độ `Làm lại câu sai` tách biệt trạng thái gốc và trạng thái làm lại, cùng ngăn kéo `Trợ lý AI` ngữ cảnh toàn bài.
- AI explain, AI feedback, AI critique từng câu Writing, transcription và trích xuất từ vựng.
- Chuỗi provider AI có xoay key và fallback giữa Groq, Cerebras, Gemini; OpenAI có thể được ưu tiên cho vocabulary khi được cấu hình.
- Phân loại từ vựng thành single word, phrasal verb, collocation, idiom và fixed expression.

##### Quản lý học tập

- Dashboard giáo viên theo chuẩn Manuscript/Editorial (sổ cái doanh thu và giờ dạy tích luỹ căn lề trái với thanh accent dọc, danh sách lịch dạy chuẩn editorial có liên kết tài liệu/phòng học thông minh, lịch tháng và bảng thông báo tích hợp tinh gọn không lồng card).
- Quản lý học viên (Students) theo chuẩn Manuscript/Editorial: danh sách học viên tối ưu layout chống cắt cụt tên tiếng Việt, dải sổ cái KPI viền hairline 1px, biểu đồ Band Trend thông minh tự động chống đè nhãn và chống tràn lề ngày tháng, bộ lọc kỹ năng cho bài thi đã làm, phân tích dạng câu hỏi yếu chuẩn hóa tên sư phạm, cùng thanh công cụ học phí & quà tặng tinh gọn không nút màu mè.
- Classroom, academics, finance, history và drive.
- Topic assignments/quest theo chặng, điều kiện đạt, phần thưởng và tiến độ học sinh.
- Live Arena và các hoạt động học từ vựng.
- Vocab notebook có đồng bộ Firestore, backup cục bộ, tombstone khi xóa và cơ chế retry khi mạng lỗi.
- Quản lý coin, reward, inventory, streak, level và lịch sử hoạt động.

#### Delivery modes and raw DOCX batches

- Every assessment has an explicit `deliveryMode`: **Exam** keeps its saved attempt, integrity and Listening replay policy; **Practice** has unlimited attempts and disables those restrictions. Legacy records with no explicit mode remain Exam.
- The Exam Library supports selected bulk conversion, publish, unpublish and publish-ready actions. Each action is revisioned, audited, idempotent and returns independent results; one failure never rolls back another record.
- `AI raw DOCX` accepts 1-20 source DOCX files with an Exam/Practice and Draft/Publish-when-ready pre-setting. It preserves upload order, uses at most two leased file workers plus two bounded Solver workers by default, and exposes each file's detection, stage, question progress, solve/explanation, validation, repair, parser round-trip and safe diagnostic state. Ready DOCX files can be downloaded from the batch panel.
- Its first AI pass is deliberately structural: it preserves visible content and rich formatting while deferring answers and evidence-based explanations to bounded per-question Solver workers. This prevents a long full-answer JSON response from being truncated before the canonical schema gate.
- Raw inputs, generated DOCX, parser/validation payloads and media live in Firebase Storage; batch state, ordered rows and leases live in Firestore. A Vercel function uses `/tmp` only as disposable scratch space. Browser retries and duplicate calls are safe because a worker must own a Firestore lease before it processes a file.
- A transient AI-provider failure is reported as `FAILED / GENERATION*` with `NOT_RUN` round-trip state, never as a DOCX parser failure. Raw-DOCX routing has its own monotonic deadline and rotates provider families before the outer watchdog expires; provider I/O and malformed JSON decoding share the same bounded retry envelope. Canonical schema, grounding, media and parser-contract gates remain fail-closed. An incomplete Solver/repair answer-evidence contract remains unpublished and can be retried explicitly from the batch panel.
- The client advances a batch only while it has queued rows and a free worker slot. Cross-tab Firestore claim contention returns the latest durable snapshot rather than a visible server error.
- Raw batch processing and output download require a Firebase-verified manager in `EXAM_MANAGER_EMAILS` (or explicit `TEACHER_EMAILS` fallback). In Vercel, set the variable to the comma-separated Firebase teacher logins (for example, `trung@ielts.os,linh@ielts.os`) before deploying; an empty allow-list deliberately returns HTTP 503. The service account also needs Firestore read/write and Firebase Storage object read/create/update/delete permission. Provision the bucket in Firebase Console before first use, then set its exact name in `FIREBASE_STORAGE_BUCKET`; `STORAGE_BUCKET_NOT_FOUND` means that the bucket is absent or the name is wrong. Set `EXAM_GENERATION_MEDIA_BASE_URL` to the canonical HTTPS site origin when generated charts/images must remain reachable outside the current production origin.

Không dùng `npx tsc --noEmit` đơn lẻ: `tsconfig.json` gốc không chứa source files và có thể báo thành công giả. Luôn dùng `npx tsc -b`.

#### Managed Listening audio

- Exam Builder uploads Listening audio directly to the project's Storage bucket through a short-lived, teacher-only signed upload ticket. The browser sends the file to Storage itself, shows progress/cancellation, and receives a stable first-party `/api/audio/...` link; it never posts a large audio body through Vercel.
- Supported managed uploads are MP3, M4A, AAC, WAV, OGG/OGA, WebM and FLAC. The upload default is 512 MiB (`MAX_AUDIO_UPLOAD_BYTES`, capped at 1 GiB); Storage verifies filename, MIME, byte count and a file signature before returning the link.
- Transcript generation resolves first-party `/api/audio/...` links back to the verified Storage object and downloads bytes directly with Firebase Admin, avoiding a self-HTTP loop through the app audio proxy. Small direct public external audio URLs remain supported through the older HTTP path with explicit timeout/size errors. Managed sources up to 384 MiB by default (`MAX_AUDIO_TRANSCRIPTION_SOURCE_BYTES`) that exceed Whisper's 23 MiB request envelope are deterministically converted to 16 kHz mono 32 kbps chunks and retain source-time timestamps when joined. The serverless-safe default is 45 minutes / five chunks; longer recordings are rejected with an explicit split instruction instead of timing out a Vercel function.
- Set `FIREBASE_SERVICE_ACCOUNT_JSON`, `FIREBASE_STORAGE_BUCKET`, `EXAM_MANAGER_EMAILS`, and the canonical `APP_ALLOWED_ORIGINS`. The upload initializer installs/validates the narrow Storage CORS rule for trusted origins, so its service account needs Storage bucket metadata/CORS update permission in addition to object permissions. Add preview origins to `AUDIO_UPLOAD_CORS_ORIGINS`; use `AUDIO_PUBLIC_ORIGIN` only when storing absolute managed audio URLs.

#### Academic Review Workbench & AI Source-Text Pipeline

- **Warm Editorial Review Workbench (`src/components_split/REVIEW_QUIZ.txt`)**:
  - Dedicated `Tổng quan` tab (`reviewSectionIdx === -1`) with Hero Summary, CSS conic-gradient Band Score donut chart, 3 circular SVG status counters (`Trả lời đúng`, `Trả lời sai`, `Đã bỏ qua`), 2×2 metric grid, 1–40 `Danh sách câu hỏi` jump matrix, and question-type accuracy progress bars.
  - Two-tab top header (`Tổng quan` & `Chi tiết`) paired with an Exam-Room-style bottom Part/Passage navigator (expanding question pills only for the active part while showing `X of Y` for inactive parts) and a resizable 50/50 Split-Workbench with sticky Listening audio bar (`Play/Pause`, scrubber, `1x / 1.25x / 1.5x / 2x` speed selector), multi-tier transcript/passage viewer, and contextual right-hand task view.
  - Inline Answer Comparison boxes (`.inline-ans-box` / `.dashed-drag-slot`) paired with a 4-button Inline Micro-Action Cluster (Teacher Lightbulb SVG, Evidence Locator Pin SVG, Audio `[MM:SS]` pill, and `AI` button) and expandable inline explanation drawers directly beneath each question line.
  - Minimalist free-form `Trợ lý AI` slide-over drawer (`380px`) backed by `POST /api/ai_review_chat`.
- **4-Tier AI Source-Text Resolution & Concise 3-Line Explanations**:
  - `resolveReviewQuestionContext` in `src/App.template.tsx` resolves section transcripts/passages across `quiz.sections[i]`, `quiz.passages[i]`, top-level `quiz.transcript` / `quiz.passage`, and DOM fallback, while extracting surrounding sentence context for numbered `[BLANK]` items.
  - `/api/ai_explain` in `api/index.py` outputs high-signal 3-line explanations (`• Bản chất:`, `• Dẫn chứng:`, `• Kết luận:`, max 75–90 words) without listing untouched options (`A–H`).

#### Security & Large Upload Policy

- **Firestore & Storage Rules (`firestore.rules`, `storage.rules`, `firebase.json`)**: Workspace documents require Firebase Authentication; teacher-managed collections and fields (`quizzes`, `transactions`, `history`, `schedules`, `examFolders`, `topicAssignments`, `realExamPackages`, `sharedLinks`) are restricted to verified `@ielts.os` teacher accounts, and students are isolated to their own PII/vocab/results.
- **API Guard & SSRF Protection (`api/index.py`)**: AI, OCR, DOCX, and media proxy endpoints enforce Origin/Firebase Bearer token checks and per-IP rate limiting (`_verify_api_request_guard`), while external image/audio fetchers block private/loopback/link-local/metadata IP ranges and validate image magic bytes.
- **Large File Support Preserved**: DOCX uploads default to 100 MB (configurable up to 512 MB via `MAX_DOCX_UPLOAD_BYTES`), AI exam page scans are not capped at 15 MB, and Firebase Storage audio rules allow up to 512 MB (`MAX_AUDIO_UPLOAD_BYTES`).

#### Practice Exam Exit, Unified 3-State Save Architecture, Quest Deck & Asset Management

- **Practice Exam Exit Without Saving (`src/components_split/ACTIVE_EXAM.txt`, `src/App.template.tsx`)**:
  - Practice exams display a `← Quay lại` button in the exam room top header (`exitPracticeExamWithoutSaving`). Clicking it prompts the student for confirmation, halts Listening audio, clears temporary exam state, and returns to the previous screen without saving or counting an attempt.
- **Unified 3-State Save UX Across All Editors (`src/App.template.tsx`, `src/WritingFeedback.tsx`, `src/components_split/EXAM_BUILDER.txt`, `src/components_split/TOPIC_ASSIGNMENTS.txt`, `src/components_split/STUDENTS.txt`)**:
  - All major save workflows (Exam Builder, Key Editor, Real Exam Package, Topic/Quest Assignments, Writing Feedback Grading, Student Profile/Gift Catalog) enforce three states: (1) inline loading spinner + disabled button (`Đang lưu...`), (2) floating top-right toast confirmation (`showSaveToast`), and (3) unsaved-changes protection (`beforeunload` + confirmation modal when closing or switching tabs with dirty changes).
- **Quest Selector Deck & Classified Permanent Inventory (`src/components_split/STUDENT_PORTAL.txt`, `src/App.template.tsx`)**:
  - The Quests portal tab uses a compact **Quest Selector Deck** (search bar + `Tất cả / Đang thực hiện / Đã hoàn thành` filters + selectable quest cards with progress bars) and renders only the active quest's stage map below instead of stacking all quests vertically.
  - Rewards Store and Inventory items render dedicated SVG artwork per item type (`renderGiftStoreIcon`), and the Permanent Inventory (`Vật phẩm Vĩnh viễn`) provides sub-category filter pills (`Tất cả`, `Khung Avatar`, `Danh hiệu`, `Linh thú`, `Giao diện`, `Khác`).
- **Teacher Confiscation of Coins & All Gift Types (`src/App.template.tsx`, `src/components_split/STUDENTS.txt`)**:
  - Teachers can confiscate any amount of OS Coins (or reset to `0`), consumables (`-1` or revoke all), permanent cosmetics (automatically unequipping active items and recording a `revokedPermanents` tombstone so anti-loss sync / `localStorage` never resurrects them), redeemed rewards (`myRewards`), or clear a student's entire inventory at once.

#### Unified IELTS & Integrated Question Taxonomy & Student Portal Filter Pill Bar

- **Pure Non-Destructive Question Classifier (`src/questionTaxonomy.ts`, `src/App.template.tsx`, `api/index.py`)**:
  - Automatically classifies 100% of questions and Writing tasks in runtime without mutating `q.type` or `q.subType` (0% risk of breaking exam room layout or scoring).
  - Canonical taxonomy across 4 distinct skills (`Listening`, `Reading`, `Writing`, `Integrated`):
    - **Listening**: `L_FORM_NOTE`, `L_TABLE`, `L_SENTENCE_SUMMARY`, `L_FLOWCHART`, `L_SHORT_ANSWER`, `L_MAP_PLAN`, `L_DIAGRAM`, `L_MCQ_SINGLE`, `L_MCQ_MULTI`, `L_MATCHING`.
    - **Reading**: `R_TFNG`, `R_YNNG`, `R_MATCHING_HEADINGS`, `R_MATCHING_INFO`, `R_MATCHING_FEATURES`, `R_SENTENCE_ENDINGS`, `R_SUMMARY_BOX`, `R_NOTE_TABLE_SUMMARY`, `R_DIAGRAM_FLOWCHART`, `R_SHORT_ANSWER`, `R_MCQ_SINGLE`, `R_MCQ_MULTI`.
    - **Writing**: Task 1 (`W_T1_LINE`, `W_T1_BAR`, `W_T1_PIE`, `W_T1_TABLE`, `W_T1_MIXED`, `W_T1_MAP`, `W_T1_PROCESS`) and Task 2 (`W_T2_OPINION`, `W_T2_DISCUSSION`, `W_T2_ADV_DISADV`, `W_T2_PROBLEM_SOLUTION`, `W_T2_TWO_PART`).
    - **Integrated**: `I_LISTENING`, `I_CLOZE_GRAMMAR`, `I_ARRANGEMENT`, `I_READING_COMP`, `I_SENTENCE_TRANSFORM`.
- **Dedicated "Integrated" Skill Tab & 2-Column Bento Grid Popover (`src/components_split/STUDENT_PORTAL.txt`)**:
  - Integrated tests receive their own dedicated tab alongside Listening, Reading, and Writing in both Exam Room and Progress sections.
  - Compact SVG Filter button next to the search bar with active badge counter, opening an expansive 2-column Bento Grid Popover (~540px) displaying 100% full text without truncation or awkward horizontal scrolling.
  - Each item features a custom checkbox, category label, and real-time test counter. Footer displays total matching tests with 1-click Clear and Apply actions.
  - Slim card presentation: When unfiltered, cards stay clean and compact with zero noisy tag clutter; when filtered, matching test cards display high-visibility accent location badges (e.g. `Part 2 · Map / Plan Labelling`).
- **Exam Builder & Review Analytics Standardization (`src/components_split/EXAM_BUILDER.txt`, `src/components_split/REVIEW_QUIZ.txt`, `src/components_split/STUDENTS.txt`)**:
  - Exam Builder replaces the hardcoded subType dropdown with a canonical Category dropdown populated dynamically by skill, and adds Task 1 / Task 2 category selectors for Writing tasks.
  - Review Quiz and Student Weakness Analytics display human-readable canonical IELTS category names.

#### Live Exam Workbench Login Screen

- **EdTech Academic UI Redesign (`src/App.template.tsx`)**:
  - Eliminated the previous pitch-black and gold-champagne palette ("Editorial Luxe") as well as generic AI template slop in favor of the **Live Exam Workbench** design archetype.
  - Background palette: Warm off-white (`#F8FAFC`), deep slate typography (`#0F172A`), and academic cobalt royal blue accents (`#2563EB`).
  - Left column interactive demo: Replaces generic AI cards with an authentic mini-workbench of the actual IELTS test room: a realistic Reading passage snippet with yellow-highlighted text and evidence pin tag, paired with a green AI callout card displaying question explanation, evidence mapping, and trap avoidance.
  - 3 Core student highlights:
    1. **Phòng thi máy tính chuẩn xác**: Giao diện và môi trường thi sát với kỳ thi thực tế.
    2. **Hệ thống AI giải thích lỗi sai cặn kẽ, chi tiết**: Dẫn chứng chính xác, phân tích cặn kẽ vì sao đúng / vì sao sai.
    3. **Kho đề Actual Tests phong phú, cập nhật liên tục**: Thư viện đề thi thực chiến phong phú được cập nhật liên tục.
  - Right column login form: Centered, minimal card displaying only the title **Đăng nhập** / **Sign in** (no redundant subtitles), crisp inputs with focus ring, and an obsidian slate button. Fully responsive on mobile with clean authenticating modal overlay.
