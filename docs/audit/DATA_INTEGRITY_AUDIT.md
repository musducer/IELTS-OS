# Data integrity audit

## Lifecycle

```mermaid
flowchart TD
  Boot[React empty state] --> Auth[Firebase Auth listener]
  Boot --> Sub[Workspace / Quiz / Live subscriptions]
  Auth --> Role[User + role; loaded/state chưa reset theo UID]
  Sub --> Cache[Cached hoặc server snapshot]
  Cache --> Clean[clean missing fields thành arrays]
  Clean --> Ready[setLoaded true]
  Ready --> UI[Teacher/student actions]
  UI --> Journal[Local journal + optimistic refs]
  Journal --> Chain[Serialized sync chain]
  Chain --> Quiz[Quiz collection batches riêng]
  Chain --> Tx[Read latest workspace in transaction]
  Tx --> Merge[Field-specific merge]
  Merge --> Persist[transaction.update]
  Persist --> Ack[Snapshot / transaction acknowledgment]
  Ack --> Clear[Remove matching journals]
```

Auth và subscriptions không có readiness gate chung; sơ đồ thể hiện execution hiện tại, không phải kiến trúc khuyến nghị. Firebase rules là ranh giới quyền độc lập.

## Xác minh theo dữ liệu

| Entity | Persistence/conflict controls | Gap |
|---|---|---|
| Students | Workspace transaction; field-level protection vocab/coins | DATA-01 outer list map xóa server-only ID; SEC-02 direct write |
| Quizzes | Dedicated docs, batches 400, revision/tombstone khi merge UI | `batch.set` whole record không precondition revision; stale upsert có thể ghi đè; chưa làm concurrency reproduction nên là review gap |
| QuizResult | Merge ID, offline queue, submission IDs | Browser chấm và client write; student ownership checks chỉ UI/logic, rules chưa enforce |
| Quest progress | Append attempt IDs, journal, union | Không phải server-authoritative award; rules shared write |
| Vocab | Dedicated cards + tombstone, snapshot ack, legacy fallback | Rules mọi owner; bounded tombstones; non-atomic workspace/card paths cần recovery tests |
| Coins/inventory | Transaction operation ID ledger, revocation/permanent merge | SEC-02, ledger cap; stale student union chưa lọc revoked perms tại mọi nhánh cần regression |
| Finance/history/schedules | Teacher-only rules fields, ID/revision/tombstones | Shared-document contention; server persistence/backup chưa chứng minh |
| Writing draft | local autosave + writingDrafts, expiry/cleanup | Owner absent in rules; local quota và account change |
| Generated raw DOCX | Durable lease/checkpoint, per-file isolation | Unit mocked pass không thay real corpus/provider/fidelity proof |

## Destructive path có bằng chứng

DATA-01 đã tái hiện assignment nguồn với dữ liệu giả. Teacher local [a] + server [a,b] vẫn chỉ ghi [a]. Transaction chỉ đảm bảo atomic/read freshness; không sửa semantic overwrite. Không xác nhận auto-write [] ngay startup. Chuỗi nguy hiểm khả dĩ: cache schema thiếu students → clean [] → loaded → user tạo/sửa học viên dựa partial state → syncData → teacher map → server mất ID. Cần emulator/browser chứng minh cả chuỗi.

SEC-02 là đường trực tiếp khác: user authenticated có thể update students/quizResults mà không đi qua syncData; invariant client không đủ. Khi containment không được chỉ disable nút.

## Các cơ chế tốt cần giữ

- Quiz collection tránh gói cả đề lớn vào workspace 1 MiB.
- Transaction/latest server, journal riêng cho result/quest/vocab/coins và snapshot server-confirmed cho một số acknowledgment.
- Listener cleanup/timer cleanup hiện có ở subscription effect; không báo leak vô căn cứ.
- Highlight canonical xử lý flat+section, segment flow gap và media preservation; regression có test.
- Service worker bypass media/Range/API/Firebase; tuyệt đối không bật cache-first audio để chữa incident.

## Recovery và hành động

Không clear browser storage trước inventory pending work. Export/chụp metadata journal ở môi trường người dùng được bảo vệ, không gửi nội dung bài/PII vào chat/log công khai. Journals quá hạn cần quarantine thay vì silent deletion (DATA-02). Ghi snapshot/version/UID/operation-id để restore có thể phân biệt valid deletion và thiếu dữ liệu. Backup/restore cloud chưa xác minh (OPS-01); không dùng union không giới hạn như universal fix. Thực hiện DATA-01, SYNC-01, AUTH-02 theo [roadmap](REMEDIATION_ROADMAP.md).

## Reproduction DATA-01 tối thiểu

Harness audit đọc source tại teacher branch `finalUpdate[key] = localVal.map((localItem: any) => { ... });`, transpile nguyên assignment bằng TypeScript rồi thực thi với serverArr=[{id:'a'},{id:'b'}], localVal=[] và localVal=[{id:'a'}]. Hai assertion lần lượt nhận length 0 và 1. Callback serverItem/merge thực tế được giữ nguyên, coinOperation=null/hasCoinLedgerFor=false. Đây là test reducer/assignment, chưa phải integration transaction ghi Firestore. Để sửa, acceptance phải test cả server document, explicit delete và concurrent create, không chỉ đổi expectation của harness.
