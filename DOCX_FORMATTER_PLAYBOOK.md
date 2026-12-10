# IELTS OS: DOCX Formatter Playbook

## Multiple-selection group boundaries — 2026-12-11

Each `[CHOICE_MULTIPLE]` block is one author-declared scoring group. The parser now assigns a stable `groupId` to all question objects emitted from that block, even when the next block has the same options. Start a new `[CHOICE_MULTIPLE]` block for a distinct Choose TWO/THREE instruction. Legacy imports lacking `groupId` are split only when nonempty instructions or group contexts prove distinct; identical legacy metadata cannot be migrated automatically without risking changed scores.

## `[CHOICE]` answer-key validation — 2026-12-11

Every `[CHOICE]` question must mark a correct option that exists in its option list, such as `*A`. A missing key or an unmatched marker such as `*Z` is an import validation error naming the question number; the parser no longer silently grades it as A. A valid `*A` still maps to zero-based option index `0`. See `tests/test_docx_choice_key_validation.py`.

## Student data API checkpoint — 2026-11-30

Nhánh `security/uid-boundary` đã nối đầy đủ các route UID-scoped trong `api/index.py` (kèm `PUT` trong CORS `allow_methods` và middleware `teacher_only` cho `/api/teacher/*`):
- **Đọc & đề thi**: `GET /api/student/bootstrap`, `POST /api/student/exams/{id}/content`, `POST /api/student/attempts/start`, `PUT /api/student/attempts/{id}/draft`, `POST /api/student/attempts/{id}/submit`, `GET /api/student/attempts/{id}/review`.
- **Quest, Package & Live Arena**: `POST /api/student/quest/start`, `POST /api/student/quest/complete` (bao gồm chấm & cấp thưởng Quest phía server), `POST /api/student/packages/start`, `POST /api/student/arena/heartbeat`, `POST /api/student/arena/stop`.
- **Rewards & Profile hẹp**: `POST /api/student/rewards/daily` (kèm streak 7 ngày), `/review`, `/purchase`, `/gacha`, `/equip` (toggle), `/use` (sinh mã `OS-XXXXXX` ghi sổ cái), `/vocabulary`, `/vocab-game` (cap 3/ngày), `/notifications/ack`, `/notifications/ack-all`, `POST /api/student/profile/ack-debt`, `/session`, `/error-dna`.
- **Teacher Refresh & Mirroring**: `POST /api/teacher/projections/refresh` xác minh teacher claim & Auth mapping, lọc bản ghi lưu trữ của học viên cũ đã xóa, bỏ qua bản sao `exam_content` dư thừa (đọc đề trực tiếp từ `quizzes/*`), dùng vòng đời transaction thực (`_begin` / `_commit` / `_rollback`), và đồng bộ ngược `history`, điểm Writing đã publish, `teacherFeedback`, `revokedPermanents` mà không ghi đè coins/results/receipts của học viên. Các lệnh học viên (`submit_attempt`, `complete_quest_node`, `arena_heartbeat`/`arena_stop`, `student_rewards`) tự mirror vào `ielts_workspace` qua Admin SDK để giao diện giáo viên và Live Arena cập nhật tức thì.
- **Container-only Quizzes**: Đề `active=False` dùng riêng trong Quest hoặc Real Exam Package được cấp quyền chỉ thông qua container hợp lệ (`allow_container_inactive=True`), còn truy cập độc lập vẫn bị từ chối 409.
- **Production Status (2026-12-03)**: Đã triển khai đầy đủ trên `https://ieltsos.vercel.app` (`dpl_8W8wbhRadpAdxGkkChqzTwFrxYRH`) và bật `firestore.secure.rules` trên `ielts-os` (Gate A/B/C/D passed); xem [release acceptance](docs/audit/STUDENT_ROLLOUT_ACCEPTANCE.md).

## Runtime hardening — 2026-11-28

API upload/OCR/transcription nay bắt buộc Firebase token; teacher quyền từ verified custom claim hoặc allow-list server, không suy ra từ domain. Backend thiếu Admin config trả 503 thay vì chạy public. Kiểm auth/role trước multipart parsing; single DOCX và supplement giữ cap file cấu hình, batch có cap tổng theo số file, scan có bounded read 100 MiB/file mặc định (`MAX_SCAN_UPLOAD_BYTES`). Không gửi audio lớn qua function; giữ signed Storage ticket flow.

Quota API dùng Firestore request-unit budgets; raw generation chỉ reserve sau khi claim việc, không tính phí poll/no-op hoặc lease resume cùng workflow. Quota hết thì giữ checkpoint và pause; không bỏ schema/grounding/media/parser gates để vượt lỗi. Runtime dependency lấy từ requirements + constraints lock. Fixtures test được sửa cho đúng paragraph/text fidelity và mock DNS/transport; không nới production source coverage để làm test xanh.

Target UID rules/migration chưa kích hoạt; xem [security migration](docs/audit/SECURITY_MIGRATION.md). Các mục lịch sử bên dưới không thay thế hợp đồng runtime hiện tại.


## Batch DOCX import

Use `POST /api/upload_docx_batch` with repeated `files` form fields to parse up to 20 DOCX files.

- Each file is validated using the same ZIP limits and parsed using the normal `parse_docx_to_quiz` contract.
- The result is ordered exactly as submitted and reports success/error for every file.
- Quest import never creates a partial Quest. The normal Exam Builder may add its ready files after the teacher explicitly confirms that valid subset.
- Teachers may remove or reorder Quest rows before confirming. The final confirmation writes test documents and ordered Quest nodes together.
- Every DOCX remains independently valid under this playbook. Do not split one passage, answer bank, or question group across files.

**Changelog:** 2026-11-06 — Fixed DOCX parser keyword subtype mutation: replaced substring matching (`"note" in lower_txt`, `"table"`, `"form"`, `"summary"`) with whole-word boundary regex (`\bnotes?\b`, `\btables?\b`, `\bforms?\b`, `\bsummar(?:y|ies)\b`) to prevent common English words like "notable", "comfortable", "information" from corrupting question subType to `NOTES`/`TABLE`/`FORM`. Added explicit `MATCHING_FEATURES` and `MATCHING_INFO` assignment for `MATCHING` questions and block-wide option sharing.
2026-10-25 — Added Unified IELTS & Integrated Canonical Question Taxonomy auto-tagging (`categoryId`) across Listening, Reading, Writing, and Integrated tests in `api/index.py`, enhanced subType detection for `TABLE`, `FORM`, `True/False/Not Given`, `Yes/No/Not Given`, and full non-destructive category inference without mutating exam room runtime mechanics.
2026-10-16 — Added AI Pedagogical Core endpoints: `POST /api/analyze_error_dna` (0ms deterministic scanner + 3-category cognitive breakdown), `POST /api/ai_explain` deconstruction payload (trapType, whyStudentWrong, paraphrasePairs, distractorBreakdown), `POST /api/review_copilot` (1-on-1 grounded tutor with double-quote citations and audio timestamp seeking), and `POST /api/writing_sandbox_coach` (perspectives, collocations, outline logic check). Added AI Exam Scanner (`POST /api/scan_exam_page`) supporting 1–5 photographed/scanned exam pages (PNG/JPG/WEBP) or PDF documents using Cloud Vision OCR (`DOCUMENT_TEXT_DETECTION`) and Vertex AI Gemini 2.5 Pro (with free fallback) structured according to this playbook and ingested via in-memory DOCX compilation. Added Edge CDN caching headers (`s-maxage=31536000, immutable`, `Accept-Ranges: bytes`) across audio and exam media.
2026-10-15 — Official IELTS External Diagram Labelling layout (clean diagram without zoom, clean label rows, inline dashed dropzones with empty question numbers, filled blue option pills, inline flag, flex-wrap option bank) and Firebase Storage image URL unescaping (`&amp;` fix). Added multi-paragraph [EXPLANATION] support.

**Purpose:** Operating manual for an AI that converts a raw IELTS Reading, Listening, Writing, or Integrated test DOCX into the parser-ready DOCX accepted by api/index.py.

**Authority:** api/index.py is the source of truth. This handbook was verified against it on 2026-10-16 by the commit that updates this changelog.

**Success condition:** The formatted DOCX parses into the intended sections, question types, visual layout, option bank, and answer keys without manual repair in Exam Builder.

**Maintenance rule:** Any change to the backend API, DOCX parser, parser tags, extraction rules, or DOCX preparation workflow must update this playbook in the same change. Frontend-only features and deployment infrastructure belong in `README.md` and `SESSION_HANDOFF.md`, respectively.

---

## 1. Non-Negotiable Rules

1. Never invent, rewrite, merge, split, simplify, or "correct" test content or answer keys. Preserve supplied material unless the teacher explicitly provides a correction.
2. Select a parser block from the actual student interaction, not merely a heading such as "Questions 27-30".
3. Use ordinary DOCX body paragraphs. The parser reads body paragraphs and body tables only. It does not read headers, footers, Word text boxes, shapes, comments, or text embedded in an image.
4. Put every parser control tag in its own plain paragraph. Do not bold, hyperlink, or put a tag inside a table cell.
5. Use exact ASCII parser syntax: square brackets, English block names, colon where shown, and a leading asterisk for normal answer-key lines.
6. Do not add generic closing tags such as [/BLANK], [/CHOICE], [/MATCHING], or [/DRAG]. Generic blocks end when the next recognised block, [PASSAGE], or [QUESTIONS] begins.
7. Inner structures may use only their documented closers: [/CONTEXT], [/FLOW], [/SLOTS], [/BOX], [/ANSWERS], and [/DIAGRAM_LABEL].
8. Each numbered question needs one answer key. A multiple-selection task needs one starred line for each correct option.
9. Preserve original question numbering and source order.
10. Put teacher explanations in [EXPLANATION] lines only. Never mix them into answer-key paragraphs.
11. Parse the final DOCX locally before upload. Compare extracted types, numbers, options, answers, explanations, evidence quotes, and timestamps against the source test.
12. Writing uses its dedicated two-task grammar below. Do not put `[PASSAGE]`, `[QUESTIONS]`, generic blocks, or answer keys in a Writing DOCX.

---

## 2. Document Skeleton

Place metadata at the beginning:

~~~text
[TITLE] VOL 9 TEST 4 ACADEMIC READING
[TIME] 60
[TYPE] Reading
~~~

Listening adds a public audio URL:

~~~text
[TITLE] VOL 8 TEST 7 LISTENING
[TIME] 30
[TYPE] Listening
[AUDIO] https://example.com/audio.mp3
~~~

Rules:

- [TIME] is parsed as an integer after stripping non-digits.
- Use Reading, Listening, Writing, or Integrated for [TYPE].
- The [AUDIO] paragraph must contain a URL only.

Use one [PASSAGE] and one [QUESTIONS] for each Reading passage or Listening part:

~~~text
[PASSAGE]
Passage title
Passage/transcript content...

[QUESTIONS]
[BLANK]
...
~~~

A later [PASSAGE] closes the previous section and starts the next one. Omitting [QUESTIONS] leaves the parser with no question block.

### Writing: exactly two task blocks

Writing has no generic questions. It must declare both Task 1 and Task 2, each with a non-empty prompt. The parser returns `writingTasks`; its `questions` array is intentionally empty and must not be used as a Writing validity check.

~~~text
[TITLE] Academic Writing Practice Test 1
[TIME] 60
[TYPE] Writing

[WRITING_TASK 1]
[TASK_TITLE] Academic Writing Task 1
[INSTRUCTIONS] You should spend about 20 minutes on this task. Write at least 150 words.
[MINUTES] 20
[MIN_WORDS] 150
[PROMPT]
The chart below shows the number of trips made by children in one country in 1990 and 2010.
Summarise the information by selecting and reporting the main features, and make comparisons where relevant.
[MEDIA] https://cdn.example.com/charts/children-trips.png

[WRITING_TASK 2]
[TASK_TITLE] Academic Writing Task 2
[INSTRUCTIONS] You should spend about 40 minutes on this task. Write at least 250 words.
[MINUTES] 40
[MIN_WORDS] 250
[PROMPT]
Some people believe public transport should receive more government funding. Discuss both views and give your own opinion.
~~~

Rules:

- `[WRITING_TASK 1]` and `[WRITING_TASK 2]` must each appear once, in that source order; both task prompts are required.
- `[TASK_TITLE]`, `[INSTRUCTIONS]`, `[MINUTES]`, and `[MIN_WORDS]` are optional. Their defaults are Task 1: 20 minutes / 150 words, Task 2: 40 minutes / 250 words.
- `[PROMPT]` begins rich prompt content. Ordinary paragraphs and tables after it are preserved until the next Writing control tag or task header.
- `[MEDIA]` is optional and is for a single chart/visual URL. It must contain one publicly reachable `https://` URL on the same paragraph. The app displays it beneath that task prompt.
- Embedded DOCX images, text in images, headers, footers, shapes, and text boxes are not extracted. Upload the chart somewhere publicly reachable, then use its HTTPS URL in `[MEDIA]`.
- Do not use `[AUDIO]`, `[PASSAGE]`, `[QUESTIONS]`, `[BLANK]`, or starred answer keys in a Writing DOCX.

### Preserved Word formatting

The parser preserves body-paragraph formatting:

- bold -> strong HTML
- italic -> emphasis HTML
- underline -> underline HTML
- alignment -> matching HTML alignment
- Word bullet/list paragraph -> visible bullet
- Word table -> HTML table

Keep original title, italic lead-in, genuine bullet lists, labels, and bold emphasis. Remove page headers/footers, answer-sheet boilerplate, teacher notes, and duplicated decorative text.

---

## 3. Universal Generic Question Grammar

Generic block types are [BLANK], [SHORT_ANSWER], [CHOICE], [CHOICE_MULTIPLE], [MATCHING], [DRAG], and [DRAG_DROP].

~~~text
[BLOCK_TYPE]
Visible instructions before the first question.
Optional option bank before the first question.

1. Question text
*correct answer
2. Next question text
*correct answer
~~~

Safe question start form:

~~~text
1. Question text
~~~

The parser also accepts 1), 1:, Question 1:, and Câu 1:, but do not mix styles.

### Answer grammar

Normal answer:

~~~text
12. The answer is ______.
*example answer
~~~

Multiple selection:

~~~text
12. Which TWO statements are correct?
*A
*C
~~~

Never write *A and C, *A,C, or *A/C.

### Teacher explanations: [EXPLANATION]

Manual teacher explanations are optional review-only data. They are stripped from the live exam and appear only in Review through Why, Locate Evidence, and Listening timestamp buttons.

Use one explanation line per question:

~~~text
[EXPLANATION] 27: Because the text states "the number of visitors has increased by 20%" [01:24].
~~~

Rules:

- The question number after [EXPLANATION] is strongly recommended and safest.
- Quotes must use straight double quotes: "quoted evidence". The app extracts quoted text for Locate Evidence.
- Listening timestamps must use [mm:ss] or [mm:ss - mm:ss]. The app converts them to seconds for audio seek.
- Put [EXPLANATION] after that question's answer key, or place a numbered [EXPLANATION] line in the passage/question area.
- Do not put [EXPLANATION] in headers, footers, comments, Word text boxes, or tables.
- If several quotes exist, Review uses the most representative extracted quote for Locate Evidence. Put the best quote first.

Explanation-only supplement files are accepted by the backend import channel. They may omit [PASSAGE] and [QUESTIONS] when their only purpose is to patch explanations:

~~~text
[EXPLANATION] 26: The speaker says "processing data she had gathered" at [12:04 - 12:10].
[EXPLANATION] 27:
The teacher note can continue on the next normal paragraph.
It is attached to question 27 until the next [EXPLANATION] tag.
~~~

In Exam Builder, use Import explanations DOCX on the open test, then Save. Explanations are matched by visible question number.

### Supplement DOCX patching

Exam Builder can patch an existing test through the backend without rebuilding the whole exam:

- Open the existing quiz and select the Passage/Section tab to replace.
- Use Replace passage from DOCX.
- If the supplement DOCX contains one [PASSAGE]/[QUESTIONS] section, it replaces the current tab.
- If it contains two sections, it replaces the current tab and the next tab.
- Metadata such as title, audience, lock status, attempts, and scheduling stays from the existing quiz.
- Use Import explanations DOCX for [EXPLANATION]-only corrections; this does not replace questions or passages.

### Shared visual body: [CONTEXT]

Use [CONTEXT] and [/CONTEXT] for a shared notes, summary, sentence, table, or flow body:

~~~text
[CONTEXT]
The first line contains [1] ______.
The second line contains [2] ______.
[/CONTEXT]
1.
*first answer
2.
*second answer
~~~

Use normal paragraphs for intended line breaks. Never split a summary into one paragraph per word or one cell per word.

---

## 4. Task-Type Recipes

### 4.1 Completion: [BLANK]

Use for fill-in, sentence completion, summary completion, notes completion, table completion, and ordinary non-drag flow-chart completion.

~~~text
[BLANK]
Questions 1-5
Complete the notes below.
Write NO MORE THAN TWO WORDS AND/OR A NUMBER for each answer.
[CONTEXT]
BOOKING FORM
Surname: [1] ______
Number of travellers: [2] ______
[/CONTEXT]
1.
*Quigley
2.
*four
~~~

- Retain official words such as summary, notes, flow-chart, or table; the frontend uses this wording to select the appropriate layout.
- A real source table should remain a real Word table. Do not fake columns with spaces.
- A permitted answer alternative can be slash-separated, for example 18 July/July 18/18th July.

### 4.2 Short answer: [SHORT_ANSWER]

Use the same grammar as [BLANK]. The frontend converts this to inline completion.

~~~text
[SHORT_ANSWER]
Questions 1-3
Answer the questions below.
Write NO MORE THAN THREE WORDS from the passage for each answer.
[CONTEXT]
The first answer is [1] ______.
[/CONTEXT]
1.
*need
~~~

### 4.3 Single-choice MCQ, TFNG, and YNNG: [CHOICE]

~~~text
[CHOICE]
Questions 10-13
Choose the correct answer.
10. What is the main reason?
A. first option
B. second option
C. third option
D. fourth option
*C
~~~

- Put one option in each paragraph.
- The answer key can be the option letter or exact option text. Standard MCQ should use letters consistently.
- Keeping the official TRUE/FALSE/NOT GIVEN or YES/NO/NOT GIVEN instruction makes the parser generate those standard options automatically.
- Do not put all options in one prose paragraph.

### 4.4 Multiple selection: [CHOICE_MULTIPLE]

~~~text
[CHOICE_MULTIPLE]
Questions 14 and 15
Choose TWO letters, A-E.
14. Which TWO benefits are mentioned?
A. option one
B. option two
C. option three
D. option four
E. option five
*A
*D
~~~

The number of starred lines must match the number requested by the instruction.

For a single `CHOICE_MULTIPLE` question object, the parser stores the distinct starred answers in `correctAnswer` as option indexes. Each distinct correct option is one IELTS scoring unit: Choose TWO counts as two and Choose THREE counts as three, while the checkbox group stays one object. The import summary, student exam metadata and maximum raw score must use scoring units rather than the number of question objects. Legacy letter-valued keys remain readable; answer order and duplicate selections do not change the score.

The student content API strips `correctAnswer` but adds server-derived `scoringUnitCount` to each `CHOICE_MULTIPLE` question. The exam UI uses this safe weight to cap checkbox selections and count progress after loading the published exam. Keep the count derived from the stored answer key on the server; never infer it from student selections.

Adjacent multiple-selection records share a scoring group only within the same passage and option bank. Legacy exams with section arrays but no `passageIndex` on flat questions use the aligned section boundaries for counting and server scoring.

The server's Live Arena heartbeat also reports answered and total scoring units, capped by each group's answer-key weight; duplicate selections do not inflate progress. Quest `node.questionCount` remains a stored-object slice limit and must not be converted to scoring units without a separate Quest selection change.

### 4.5 Matching information, people, and features: [MATCHING]

~~~text
[MATCHING]
Questions 20-23
Match each statement with the correct researcher, A-C.
NB You may use any letter more than once.
[LEFT_TITLE]
[RIGHT_TITLE] List of Researchers
List of Researchers
A. Professor Alpha
B. Dr Beta
C. Mr Gamma
20. Important sounds must remain consistent.
*B
21. The tones used in crying help babies learn later.
*C
~~~

- Put the complete option bank before the first numbered question.
- Use one paragraph per option.
- Matching answer keys may be letters or exact option text, for example *B or *Dr Beta.
- The parser stores ordinary matching-with-text answers as clean option text. The exam UI shows an IELTS-style radio grid with A/B/C columns and a legend table underneath.
- Use [LEFT_TITLE] for the first table column when the source has a custom heading. Leave it blank if the source first column is blank.
- Use [RIGHT_TITLE] for the legend heading under the grid, for example List of Researchers, List of options, First invented or used by, etc. Do not hardcode a generic title when the source uses another one.
- If the source is matching information with letter-only columns and no legend, options may be plain A, B, C, etc.; then the answer remains the letter and no legend table is shown.
- Do not use this for card-drag tasks; use [DRAG] instead.

### 4.6 Matching headings: [MATCHING] plus [HEADING_SLOT]

Heading matching uses markers in the passage and questions in the question block:

~~~text
[PASSAGE]
Passage title
[HEADING_SLOT]
A. First passage paragraph...
[HEADING_SLOT]
B. Second passage paragraph...

[QUESTIONS]
[MATCHING]
Questions 27-32
Choose the correct heading for each paragraph from the list below.
List of Headings
i. First heading
ii. Second heading
iii. Third heading
27. Paragraph A
*Third heading
28. Paragraph B
*First heading
~~~

Rules:

- Put [HEADING_SLOT] immediately before every passage paragraph that needs a heading.
- Roman heading prefixes must be literal: i., ii., iii.
- New formatted DOCX should use the exact heading text as the answer key, not a Roman-only value. The parser still accepts Roman keys such as *iv and maps them to heading text for legacy files.
- In the live exam UI, heading slots show the question number when empty and the heading text when filled. Roman numerals are not shown inside the passage slot or heading cards.
- Keep the word heading in the visible instruction so the parser chooses the heading renderer.
- Do not convert headings into A/B/C options.

### 4.7 Two-column card drag: [DRAG]

Use when students drag full option cards to independent rows, such as Activities -> Benefits or Person -> Responsibility.

~~~text
[DRAG]
Questions 27-30
How will Kathy benefit from each activity?
Choose FOUR answers from the box and write the correct letter, A-F, next to questions 27-30.
[LEFT_TITLE] Activities
[RIGHT_TITLE] Benefits
[CONTEXT]
[27] going to Mechanical Engineers' Society meetings
[28] visiting different workplaces
[29] getting some work experience abroad
[30] attending an international conference
[/CONTEXT]
A. broadens practical experience of the field
B. chance to publicise own work
C. effective way of keeping up-to-date
D. looks good on a CV
E. provides useful access to resources
F. way to make useful contacts
27.
*way to make useful contacts
28.
*provides useful access to resources
29.
*broadens practical experience of the field
30.
*chance to publicise own work
~~~

Critical rules:

- Use [DRAG], not [MATCHING].
- Keep left-side rows inside [CONTEXT], each beginning with its literal marker [27].
- Use [LEFT_TITLE] and [RIGHT_TITLE] exactly; they remove ambiguity.
- Options are full-text cards. The answer key must be the full option text, never *A, *0, or *1.
- Retain any source instruction about answer reuse.

### 4.8 Summary drag and flow-chart drag

Summary drag uses [DRAG] with a continuous context:

~~~text
[DRAG]
Questions 27-28
Complete the summary using the list of words below.
[CONTEXT]
The committee receives [27] ______ from staff.
The [28] ______ of the programme include practical work.
[/CONTEXT]
A. management
B. outcomes
C. workshops
27.
*management
28.
*outcomes
~~~

Flow-chart drag uses [FLOW_DRAG]:

~~~text
[FLOW_DRAG]
Questions 31-32
Complete the flow-chart below. Choose the correct answer and move it into the gap.
[FLOW]
Raw material is collected [31] ______
The material is processed [32] ______
[/FLOW]
OPTIONS:
A. by hand
B. in a kiln
31.
*by hand
32.
*in a kiln
~~~

- One flow node per paragraph is safest.
- Put every option after OPTIONS: and before numbered answer keys.
- Flow-drag answer keys must be full card text, not letters.

### 4.9 Map/plan labelling with a radio grid: [MATCHING]

Use normal matching when the student chooses a letter in a grid/table beside a map. This is not a drag task.

~~~text
[MATCHING]
Questions 15-20
Label the map below. Write the correct letter, A-I, next to questions 15-20.
IMAGE: https://example.com/map.png
[LEFT_TITLE]
A
B
C
15. Staffroom
*A
16. Administration
*B
~~~

Rules:

- This is the same IELTS-style radio grid as matching information/features.
- Use plain letter options (A, B, C...) when the map/plan itself already contains the letter labels and there is no legend table.
- Do not add a [RIGHT_TITLE] or option-description legend unless the source paper has one.
- Do not convert this to [MAP_DRAG] unless the student really drags cards onto image slots.

### 4.10 Map/plan cards dropped onto image slots: [MAP_DRAG]

~~~text
[MAP_DRAG]
Questions 16-20
Label the map. Choose the correct answer and move it into the gap.
IMAGE: https://example.com/map.png
[SLOTS]
16: x=45.4, y=41.8, w=13.0, h=6.0
17: x=12.0, y=57.0, w=13.0, h=6.0
18: x=28.0, y=7.0, w=13.0, h=6.0
19: x=68.0, y=12.0, w=13.0, h=6.0
20: x=70.0, y=57.0, w=13.0, h=6.0
[/SLOTS]
OPTIONS:
A. Cookery room
B. Games room
C. Kitchen
D. Pottery room
E. Sports complex
F. Staff accommodation
16.
*Kitchen
17.
*Sports complex
18.
*Cookery room
19.
*Pottery room
20.
*Staff accommodation
~~~

- IMAGE:, [SLOTS], [/SLOTS], and OPTIONS: are required.
- Coordinates are percentages of the original image. x,y are slot-centre coordinates; w,h are optional.
- Measure against the source image, not a resized screenshot.
- Map-drag answer keys are full card text, never option letters or indices.

### 4.11 Diagram labelling with free text boxes: [DIAGRAM_LABEL]

Use for diagrams where a visible box contains normal explanatory text and one or more answer gaps.

~~~text
[DIAGRAM_LABEL]
Questions 34-37
Label the diagram below.
Choose ONE WORD ONLY from the passage for each answer.
IMAGE: https://example.com/diagram.png
IMAGE_MAX_WIDTH: 860
IMAGE_MODE: TEXT_BOXES
IMAGE_ASPECT_RATIO: 1186 / 400

[BOX mound-top x=8.5 y=1.5 w=27.8 h=23.3]
top of the mound
permits [37] ______
[/BOX]

[BOX network x=68.3 y=1.3 w=31.0 h=51.8]
Network of [34] ______
helps to give the termites
a constant [35] ______
supply and to maintain a
limited temperature range
[/BOX]

[BOX cellar x=1.2 y=73.3 w=33.0 h=23.8]
Cellar to aid control of
[36] ______ levels in mound
[/BOX]

[ANSWERS]
34. *tunnels
35. *air
36. *moisture
37. *evaporation
[/ANSWERS]
[/DIAGRAM_LABEL]
~~~

Critical rules:

- One [BOX] is one complete visual label box. It must contain ordinary label text and every intended [number] ______ gap.
- A box may contain multiple gaps. The network box above emits questions 34 and 35 but remains one visual box.
- Use descriptive box ids such as network, mound-top, or cellar.
- x,y,w,h are percentages of the full image, measured from its top-left corner.
- IMAGE_ASPECT_RATIO must equal the real source pixel ratio. Never estimate it from a Word screenshot.
- IMAGE_MAX_WIDTH is optional and controls exam display size without changing coordinates. Use it when a diagram is visually too large; 860 is the default, allowed practical range is about 520-1180.
- IMAGE_MODE: TEXT_BOXES is mandatory for new free-box diagrams.
- Use separate paragraphs inside a box for required visual line breaks; the parser preserves them.
- Add targetX and targetY only when an extra connector line is needed. Omit them when the original image already contains its own connector.
- A literal marker [34] creates the question. 34 ______ does not.
- Do not use legacy OVERLAY for new text-box diagram work.

### 4.12 External Diagram Labelling (Side-by-Side Layout)

When a test includes a map, plan, flowchart, or diagram where the labels or answers are placed **outside** or **beside** the image (rather than direct overlaid text boxes or slot coordinates), use external diagram labelling. The UI renders this matching the official computer-delivered IELTS interface:
- **Left Column**: Clean diagram/map `<img>` with `object-fit: contain;` without any artificial zoom button or container card (zoom lightbox is strictly reserved for Writing Task 1 visual review).
- **Right Column**:
  - Question rows rendered cleanly without outer card borders or backgrounds. Leading numbers and literal `[xx]` markers are stripped from the label text so only the clean label appears (e.g. `Cooling Tower`).
  - **Inline Dashed Dropzone**: Placed directly to the right of the label text (`min-width: 165px; min-height: 34px; border: 1.5px dashed #334155; border-radius: 5px;`). When empty, it displays the bold question number inside (`21`, `22`). When filled, it displays the selected option pill (e.g. `F. old air is removed`, border `1.5px solid #2563eb`, background `#eff6ff`).
  - **Inline Bookmark/Flag**: Directly to the right of each dropzone.
  - **Draggable Option Bank**: Clean flex-wrap layout (`gap: 8px; margin-top: 18px;`) placed directly beneath the questions. Draggable option pills include letter prefixes (`A. ...`, `B. ...`), with NO grey container box and NO redundant heading/label.

#### 4.12.1 Drag-to-Drop beside Diagram: `[DRAG]` or `[MAP_DRAG]`
Use `[DRAG]` with `IMAGE: <url>` (or `[MAP_DRAG]` without `[SLOTS]`):

~~~text
[DRAG]
Questions 11-15
Label the plan below.
Choose FIVE answers from the box and move them next to questions 11-15.
IMAGE: https://example.com/orchard-farm.png
OPTIONS:
A. Administration building
B. Apple packing shed
C. Cafe and gift shop
D. Children's play area
E. Farm machinery museum
F. Picnic tables and BBQ
G. Strawberry picking field
H. Visitor information booth
11. Farm entrance
*H
12. Main orchard track
*A
13. Central picnic lawn
*F
14. Fresh produce outlet
*B
15. Adventure playground
*D
~~~

Rules:
- Include `IMAGE: <https-url>` on its own line after the instruction lines. Firebase Storage URLs with query parameters (`?alt=media&token=...`) are automatically unescaped (fixing `&amp;` double-escaping) and preserved cleanly.
- `OPTIONS:` introduces the available draggable cards (letter prefix optional).
- Each question has its prompt text (e.g. `11. Farm entrance`). If `[11]` is omitted, the parser automatically appends `[11]` to form the dropzone.
- Answer keys (e.g. `*H` or `*H. Visitor information booth` or `*Visitor information booth`) are automatically resolved to the exact matching option string.
- If `[MAP_DRAG]` is used without `[SLOTS]`, the parser automatically falls back to this side-by-side external drag layout so no questions are lost.

#### 4.12.2 Fill-in Blanks beside Diagram: `[BLANK]`
Use `[BLANK]` with `IMAGE: <url>` (or `[DIAGRAM_LABEL]` without `[BOX]` markers):

~~~text
[BLANK]
Questions 21-25
Label the diagram below.
Write NO MORE THAN TWO WORDS AND/OR A NUMBER for each answer.
IMAGE: https://example.com/water-purifier.png
IMAGE_MAX_WIDTH: 780
21. Coarse gravel filter captures [21] ______ and leaves.
*sediment
22. Fine sand layer eliminates [22] ______ particles.
*microscopic
23. Activated charcoal removes chemical [23] ______.
*contaminants
24. UV chamber neutralizes harmful [24] ______.
*bacteria
25. Final storage tank capacity: [25] ______ litres.
*500
~~~

Rules:
- Include `IMAGE: <https-url>` on its own line.
- Optional `IMAGE_MAX_WIDTH: <number>` specifies the maximum display width in pixels.
- If `[DIAGRAM_LABEL]` is written without any `[BOX]` definitions, the parser gracefully falls back to this external side-by-side blank layout with all answer keys intact.

---

### 4.13 Multi-Paragraph Explanations: `[EXPLANATION]`

Teachers and course authors often write detailed explanations with multiple paragraphs (e.g., breakdown, quoted evidence, distractor analysis).

~~~text
[EXPLANATION]
For question 21, the author contrasts traditional water filtration with modern ceramic membranes in the third paragraph of Section B: "Unlike conventional sand beds, ceramic micro-filtration blocks particles down to 0.1 microns."

This directly proves that the filter's primary function is sediment and micro-particle removal. Option B is incorrect because chemical contaminants are treated in the downstream activated carbon phase, not the initial membrane filter.
~~~

Rules:
- An `[EXPLANATION]` tag can target a single question (`[EXPLANATION 21]`), a range (`[EXPLANATION 21-24]`), or omit the number if placed directly under question 21.
- All subsequent plain paragraphs (until the next tag `[...]`, next numbered question `^\d+[\.\)]`, or option line) are captured into the active question's explanation.
- Paragraph breaks (`\n\n`) are preserved throughout the parsing pipeline and rendered in the Review Quiz as separate spaced `<p>` paragraphs.
- Never let an explanation paragraph leak into question text or get flattened into a single monolithic run.
- Explanations for Listening questions can include single timestamps (`[01:24]`) or range timestamps (`[02:14 - 02:18]`, `[02:14 – 02:18]`, `[02:14 — 02:18]`). The parser tolerates hyphen, en-dash, em-dash, minus, `~`, or `to`, and optional hours (`hh:mm:ss`). In Review Quiz, both single and range timestamps render as clickable inline badges that seek audio to the start seconds and jump to the matching transcript block.

---

## 5. Parser Hazards

1. Do not rely on OCR. Text inside images is never parsed.
2. Keep option-bank entries one per paragraph. A prose paragraph that begins with A. may be misread as an option.
3. Preserve visible words summary, note, flow-chart, flowchart, map, plan, label, and heading; the parser uses them as layout hints.
4. A map/diagram with no accessible IMAGE: URL produces no corresponding questions.
5. A map drag task with no valid slots falls back automatically to an external side-by-side drag layout.
6. A diagram with no valid boxes falls back automatically to an external side-by-side diagram layout.
7. Generic answer keys require a leading asterisk. Do not put explanations after it.
8. For matching headings, retain both passage [HEADING_SLOT] markers and Roman option prefixes, but use heading text as the new answer key.
9. For every drag task, full option text is safer and required for [DRAG], [FLOW_DRAG], and [MAP_DRAG].

---

## 6. Mandatory Preflight

### Content checklist

- [ ] [TITLE], [TIME], and [TYPE] present.
- [ ] Reading, Listening, and Integrated: every part has [PASSAGE] then [QUESTIONS].
- [ ] Reading, Listening, and Integrated: every source question appears once, in original order and has an answer key.
- [ ] Writing: exactly one [WRITING_TASK 1] and one [WRITING_TASK 2], each with non-empty [PROMPT] content.
- [ ] Writing: every optional chart/visual is a single public HTTPS URL in [MEDIA], not an embedded DOCX image.
- [ ] Multiple selection has one starred line per correct option.
- [ ] Option banks are complete and in original order.
- [ ] Matching grid has correct [LEFT_TITLE]/[RIGHT_TITLE] when the source table/legend has headings.
- [ ] Matching features parse to clean option text; letter-only matching information may remain A/B/C.
- [ ] Drag answer keys use full card text.
- [ ] Optional [EXPLANATION] lines use straight quotes and valid [mm:ss] timestamps.
- [ ] Heading tasks use [HEADING_SLOT], Roman-prefixed option bank, and heading-text answer keys.
- [ ] Map/diagram URL is publicly reachable via HTTPS.
- [ ] Map/diagram coordinates use the original image ratio.
- [ ] Diagram boxes include visible text beside every gap.

### Local parser check

Run from repository root:

~~~powershell
@'
import sys
sys.path.insert(0, 'api')
from docx import Document
from index import parse_docx_to_quiz

quiz = parse_docx_to_quiz(Document(r'C:\path\to\formatted.docx'))
for task in quiz.get('writingTasks', []):
    print('Writing task', task['taskNumber'], task['minimumWords'], task['recommendedMinutes'], task.get('mediaUrl'), task['prompt'])
for q in quiz['questions']:
    manual = q.get('manualExplanation') or {}
    print(q['passageIndex'], q['type'], q.get('subType'), q['text'], '=>', q['correctAnswer'], manual.get('parsedQuotes'), manual.get('parsedTimestamps'))
'@ | .\.venv\Scripts\python.exe -
~~~

Verify manually:

- section count and question count;
- Writing: both task prompts, minutes, minimum words, and optional media URL; Writing correctly has no generic questions;
- each emitted type/subtype;
- option order;
- all answer values;
- heading-text answers for matching headings;
- ordinary matching answer text;
- full-text drag answers;
- optional manualExplanation raw text, parsed quotes, and parsed timestamps;
- diagram TEXT_BOXES, real aspect ratio, shared box count, and one question per marker.

---

## 7. Update Contract

This file is part of the parser contract.

Whenever api/index.py changes a DOCX grammar, supported block type, answer mapping, formatting-preservation rule, map/diagram field, or parser heuristic:

1. Update this handbook in the same commit.
2. Update the verification commit/date at the top.
3. Add a changelog entry.
4. Explicitly tell the teacher in the completion message which handbook rule changed.

Do not silently change parser behaviour while leaving this handbook stale.

## 8. AI Provider Key Pool

### Raw-DOCX batch access

- `POST /api/exam-generation/batches`, its batch-status route, and generated-DOCX download route require a Firebase ID token from an email explicitly listed in server-side `EXAM_MANAGER_EMAILS` (or the legacy `TEACHER_EMAILS` fallback).
- Firebase Admin must initialize from `FIREBASE_SERVICE_ACCOUNT_JSON` before the token is verified. A missing allow-list or Admin configuration is a server configuration failure, not a malformed DOCX.
- The browser must surface FastAPI's `detail` value for a non-2xx response so a configuration failure is actionable instead of being shown as a generic AI error.
- `POST /api/exam-generation/batches/{batch_id}/advance` claims exactly one ordered source row under a Firestore lease. The client may request at most two concurrent advances; duplicate/retry requests cannot process a third file or overwrite a live lease.
- `POST /api/exam-generation/batches/{batch_id}/retry` requeues only an explicit teacher-requested provider/AI-contract failure (`GENERATION*`, `QUESTION_SOLVE`, or `QUESTION_REPAIR`). It creates a fresh job ID while retaining the source blob and bounded retry history. Parser, media, grounding and source-format reviews are never auto-retried or published.
- A provider timeout occurs before a rendered DOCX exists: it must end as `FAILED` with `GENERATION_TIMEOUT` and `round_trip_state=NOT_RUN`. Do not label it as a parser-contract failure. The default bounded provider policy is two attempts of up to 90 seconds. The raw-DOCX adapter also gives its router a smaller monotonic deadline and per-request cap, so one stuck upstream call cannot survive the outer watchdog or exhaust every provider family before fallback runs.
- Canonical JSON decoding is inside that same provider retry envelope. A malformed model response may consume the remaining bounded provider attempt, but a successfully decoded payload must still pass `CanonicalExam.from_dict`, grounding, media, rendering and parser round-trip gates. The parser may normalize a malformed *optional* `slots`/`diagram` placeholder only when that question type cannot use it; MAP_DRAG coordinates and DIAGRAM_LABEL geometry remain strict and are never guessed, repaired or silently discarded.
- The initial `generate` call is structure-only: it must preserve all visible source/question/formatting fields, leave `correct_answers` empty and omit question explanations. Bounded `SOLVER` workers then add correct answers and source-grounded explanations per question. This split is mandatory for large raw DOCX files so an oversized all-in-one answer payload cannot be truncated before schema validation.
- Durable raw-DOCX workers always run at least one Solver worker (bounded to four). A zero-worker setting is valid only for isolated deterministic tests that already supply answers; it must never be used for a structure-only production batch.
- If all bounded attempts return malformed JSON, or valid JSON then fails the canonical/Solver contract, the final raw model response is retained only inside that job's private Storage result payload for diagnosis. It is never copied to the public Firestore batch row or UI; all schema/grounding/parser gates still fail closed.
- Source DOCX bytes, output DOCX, canonical/parser/issue payloads and extracted media are durable Firebase Storage artifacts. Firestore batch rows contain only ordered summaries, progress, diagnostics and private blob references; never put a full canonical exam or parser payload in the batch document.
- The configured `FIREBASE_STORAGE_BUCKET` must already exist. A row marked `STORAGE_BUCKET_NOT_FOUND` is intentionally failed before generation; provision the bucket or correct its exact name, then submit a new batch. Never downgrade this to Vercel filesystem storage.
- A worker may use a temporary local directory only while extracting, rendering and parser-verifying one leased source. It must upload output/media/JSON before setting the row to `READY_FOR_REVIEW`, `PUBLISHED`, `MANUAL_REVIEW`, or `FAILED`. No API response may reveal local paths.
- Question progress is a heartbeat: `stage`, total/completed/failed questions and repair attempt update the lease while question workers run. Raw-DOCX defaults to two parallel Solver workers to avoid upstream burst rate limits; deployments may raise the bounded setting only after provider capacity is verified. A lease expiry means retry/resume, not a completed result.
- For a raw DOCX containing a chart or image, configure `EXAM_GENERATION_MEDIA_BASE_URL` to the canonical HTTPS IELTS OS origin (or use a trusted configured production origin). If its managed media cannot be stored, bound, embedded and round-tripped exactly, the file remains fail-closed in manual review.

Backend AI routes distribute requests across configured keys and fail over when one provider/key is rate-limited:

- Groq text and Whisper: `GROQ_API_KEY`, `GROQ_API_KEY_2`, etc., or comma-separated `GROQ_API_KEYS`.
- Gemini text/audio fallback: `GEMINI_API_KEY`, `GEMINI_API_KEY_2`, etc., `GOOGLE_API_KEY`, or comma-separated `GEMINI_API_KEYS`.
- Affected routes include transcript generation, AI feedback, AI vocabulary, and AI Why/explanation.
- Groq Whisper remains first for audio transcription because it returns machine timestamps; Gemini is fallback transcript-only.

## Changelog

- **2026-10-16**: Added AI Exam Scanner (`POST /api/scan_exam_page`) supporting 1–5 photographed/scanned exam pages (PNG/JPG/WEBP) or PDF documents using Cloud Vision OCR (`DOCUMENT_TEXT_DETECTION`) and Vertex AI Gemini 2.5 Pro (with free fallback) structured according to this playbook and ingested via in-memory DOCX compilation. Added Edge CDN caching headers (`s-maxage=31536000, immutable`, `Accept-Ranges: bytes`) across audio and exam media.
- **2026-10-15**: Added External Diagram Labelling (Section 4.12: side-by-side 2-column layout for `[DRAG]`/`[BLANK]` with `IMAGE:`, click-to-zoom lightbox modal) and multi-paragraph `[EXPLANATION]` parsing (Section 4.13: newline preservation across multiple paragraphs without leakage into question text).
- **2026-09-09**: Documented Firebase Admin initialization and explicit manager allow-list requirements for protected AI raw-DOCX batch routes; configuration failures are surfaced as actionable API details.
- **2026-09-10**: Raw-DOCX batches use Firestore leases and Firebase Storage artifacts instead of a Vercel filesystem. Each source is processed in ordered, independently resumable rows with two file-worker slots, question-stage heartbeat progress, authenticated DOCX download and durable managed-media delivery.
- **2026-09-11**: The canonical pre-solver gate tolerates provider list/string placeholders only for optional map/diagram fields on ordinary questions. Format-bearing MAP_DRAG and DIAGRAM_LABEL data remains fail-closed, so this removes harmless provider-shape noise without weakening rendered-format verification.
- **2026-09-11**: Provider routing is deadline-aware for raw DOCX jobs, Solver/repair responses use an explicit answer-plus-evidence JSON contract, and private response artifacts preserve both generation and question-contract failures for reproducible diagnosis.
- **2026-09-10**: Added an actionable `STORAGE_BUCKET_NOT_FOUND` diagnostic for unprovisioned/misnamed Firebase Storage buckets; invalid durable infrastructure fails one row without masking it as a DOCX parse error.
- **2026-09-09**: Added the production AI raw-DOCX transformation contract. Source DOCX media is extracted from OOXML, hash-bound to one declared canonical question/writing-task location, re-embedded into the rendered IELTS OS DOCX, and must survive direct `api.index.parse_docx_to_quiz` round-trip verification. The pipeline fails closed for unbound, duplicated, altered, or inaccessible media; it never substitutes a chart or diagram URL.
- **2026-09-09**: Pipeline output is canonical-first: run-level bold/italic, paragraph alignment, explicit answer/explanation grounding, bounded question repair, deterministic rendering, direct parser verification, and per-file failure isolation. Generated documents are obtained through authenticated job downloads, never by exposing filesystem paths.

- **2026-09-08**: Added `[TYPE] Writing` parsing through two required `[WRITING_TASK n]` prompt blocks, optional HTTPS `[MEDIA]`, and question-less Writing validation for single and batch import.
- **2026-08-31**: Updated matching-grid contract: optional [LEFT_TITLE]/[RIGHT_TITLE], feature legends under the radio grid, letter-only info grids without legends, heading-text answer keys for Matching Headings, and optional IMAGE_MAX_WIDTH for diagram display sizing.
- **2026-08-30**: Added optional [EXPLANATION] grammar for teacher review explanations, parsed quoted evidence, and Listening timestamps.
- **2026-08-30**: Added backend supplement DOCX import for replacing passages/sections and explanation-only files; ordinary [MATCHING] now stores clean option text, with Matching Headings retaining Roman compatibility for legacy files.
- **2026-08-28 / c93eee0**: Initial complete handbook. Covers metadata, passages, generic blocks, completions, MCQ, multi-selection, matching headings, two-column drag, flow drag, map drag, and free-box diagram labelling.

## Managed Listening audio API — 2026-09-13

- `POST /api/exam-audio/uploads` and `POST /api/exam-audio/uploads/{uploadId}/complete` are Firebase-manager-only endpoints. The browser uploads the file directly to the signed Storage `PUT`; never send a large audio multipart body through a Vercel API route.
- Completion validates object ownership, approved filename/MIME/byte count and a small audio signature before returning the stable same-origin `/api/audio/...` URL. That URL carries an opaque token and preserves byte ranges for the native Listening player.
- `POST /api/ai_transcribe` treats `/api/audio/...` as an internal Storage reference, not as an HTTP URL to fetch through the public proxy. It reuses the audio-key decoder, validates the `exam-audio/` path/token, downloads directly with Firebase Admin, then sends bytes into the existing transcription provider path. Small direct public external audio URLs still use the bounded HTTP download path; malformed internal tokens must fail as internal resolve errors, never as external downloads. Managed assets are chunked deterministically and offset to absolute source timestamps when they exceed Whisper's request envelope. The production cap is 45 minutes / five chunks to remain inside Vercel's 300-second execution budget.
- `imageio-ffmpeg` is an API dependency, not a frontend dependency. Keep it available in production so the timestamp-preserving chunk route works even when the Vercel image has no system `ffmpeg`/`ffprobe` binary.

## Student Vocab Blitz reward API (audit follow-up)

`POST /api/student/rewards/vocab-game` now uses `action: "start"` with an idempotent `requestId` and up to 40 saved card IDs. The server reads cards under the verified learner UID, creates a private 30-step challenge, and returns only prompts, shuffled option tokens and display text. `action: "bank"` submits the ordered selection transcript with the run ID and an idempotent request ID. The server verifies the transcript and computes coins; client `correctCount` and `awardedCoins` are rejected. A run's reward day is the Vietnam calendar day on which it started, so an offline queued bank can sync later without moving the award into a different day's limit. The API never returns the correct option token.
