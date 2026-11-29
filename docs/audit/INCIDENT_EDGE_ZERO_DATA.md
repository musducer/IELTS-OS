# Edge normal profile hiển thị zero, InPrivate có dữ liệu

## Trạng thái

Observed behavior do người dùng cung cấp. **Root cause NOT VERIFIED**, chưa truy cập profile Edge bị ảnh hưởng, chưa so cùng UID/project/origin/build và server snapshot. Không kết luận Firestore bị xóa hoặc do cache đơn thuần. InPrivate là context mới khác nhiều yếu tố: identity, localStorage/IndexedDB/SW/extensions/cookies/token.

## Bằng chứng và xếp hạng giả thuyết

| Rank | Hypothesis | Evidence / confidence | Cách xác minh |
|---|---|---|---|
| 1 | Cached/partial workspace được coi ready, hoặc listener lỗi không báo | SYNC-01 code verified; medium về incident | So source/build, fromCache/hasPendingWrites/exists, error callback trong staging |
| 2 | Normal dùng account/token/project/origin khác hoặc giữ state account trước | AUTH-02; medium | So UID/email/projectId/origin trong app context, không copy ID token |
| 3 | Storage access exception/quota làm ngắt auth/session lifecycle | REL-01; medium-low | Console stack và Application storage quota, thử fixture throw |
| 4 | SW/app bundle cũ hoặc schema local cũ | SW v11/cache-first asset; không xác minh build cũ đang dùng; medium-low | Hash script URL và SW controller/script/cache metadata hai phiên |
| 5 | Pending local writes/partial stale teacher write đã làm mất records | DATA-01 destructive assignment reproduced; quan hệ incident low | Metadata pending writes + authorized server read/backup counts; không flush queue khi chưa xem |
| 6 | Extension/tracking prevention/network chặn Firebase | Chưa có log; low | Network error/blocked reason; profile test kiểm soát extension trên staging |

Nguồn: [src/App.template.tsx:6641](../../src/App.template.tsx#L6641), [src/App.template.tsx:6820](../../src/App.template.tsx#L6820), [src/App.template.tsx:6579](../../src/App.template.tsx#L6579), [src/main.tsx:155](../../src/main.tsx#L155), [public/sw.js:2](../../public/sw.js#L2).

## Chuỗi lỗi khả dĩ và data-loss impact

Cold React state → listener không gated auth → cache thiếu field → clean→[] → loaded=true → UI zero. Network/permission failure không có callback để chuyển sang error. Foreground getDocFromServer có thể chữa state nếu thành công nhưng lỗi chỉ console.debug. Đường này giải thích UI zero có thể có mà chưa có deletion.

Nếu teacher tiếp tục thao tác ghi với danh sách partial, DATA-01 có thể bỏ server-only students. Không có bằng chứng startup tự ghi [] trong incident. Cached empty collection có protection khi đã có visible quizzes, nhưng không phải hydration gate workspace hoàn chỉnh.

## Immediate containment không phá dữ liệu

1. Dừng thao tác tạo/xóa/sửa và submission từ phiên zero; giữ tab/profile hiện tại để giữ evidence. Nếu đang thi, ghi nhận trạng thái và yêu cầu giáo viên điều phối trước khi logout/reload.
2. Không Clear browsing data, Clear site data, delete IndexedDB, unregister SW hoặc force flush pending writes.
3. Operator có quyền đọc server kiểm metadata/counts và backup, không chép dữ liệu học viên/đề/credential vào báo cáo công khai.
4. Chỉ chuyển sang InPrivate như biện pháp tạm khi xác minh cùng user/project/server data và không làm mất attempt đang dở. Chưa phải permanent fix.

## Edge DevTools — hướng dẫn giữ bằng chứng

Mở ở dashboard, không thử vô hiệu hóa bảo vệ phòng thi. F12 → Console bật Preserve log, ghi thời gian và loại lỗi (permission-denied, unavailable, quota, auth), stack file/line; che email/nội dung trước chia sẻ. Không paste token/cookie/service-account.

Network: Preserve log, lọc firestore/googleapis/identitytoolkit/securetoken và /api; ghi status, blocked reason, timing, origin và service-worker source. Firestore streaming không suy ra empty từ HTTP 200; không gửi HAR thô vì chứa Authorization và nội dung học viên.

Application → Local Storage: ghi **key names, byte size và timestamps** của exam state/draft, offline results, quest submissions, pending workspace/quiz/vocab/coin; không xóa. Keys theo email vẫn là dữ liệu nhạy cảm. Application → IndexedDB: ghi tên database/store và tình trạng access errors; không sửa object hoặc export raw public. Storage usage: xem quota, không bấm Clear.

Service Workers/Cache Storage: ghi controller/script URL, active/waiting/version/cache names; so JS hashed filename ở Network giữa normal/InPrivate. DevTools không có đảm bảo app version field, lấy asset hash + deployment metadata được operator xác nhận.

Identity: template hiện không expose SDK Auth instance thành API công khai. Khi operator/dev được phép, đặt breakpoint tại `onAuthStateChanged` để xem user.uid/projectId/email **tại máy**, so hai phiên; không thực thi lệnh mint/copy token. Không tin role label là bằng chứng cùng UID.

Snapshot metadata: breakpoint `applyWorkspaceSnapshot` và `applyQuizCatalogSnapshot`, chỉ ghi `exists`, `metadata.fromCache`, `metadata.hasPendingWrites`, field names/counts (không nội dung); `writeInFlightRef`, pending journal count tại sync breakpoint. Pending-write metadata chỉ phản ánh snapshot đó, không chứng minh mọi mutation đã được server ack.

## Reproduction matrix (manual/staging)

Mọi scenario dưới đây **NOT RUN trên Edge/profile thật**. Dùng Firebase emulator/test project với 2 synthetic users, cùng build; bật instrumentation chỉ metadata. Trước mỗi test lưu baseline counts và pending queue.

| Scenario | Steps | Expected |
|---|---|---|
| Fresh/normal/InPrivate | Cùng origin/build/UID, login | Server-backed IDs/counts tương đương |
| Old profile / old build | Seed schema local cũ và SW cũ, upgrade | Migration rõ ràng, không ready-empty im lặng |
| Hard reload / tabs | Reload khi có unacked answer; mở tab thứ hai | Không mất answer/double submission, không stale overwrite |
| Logout/login / A→B | Trì hoãn sync A, đổi account B | Không leak/replay A, server-ready reset |
| Expired token / permission denied | Mock token expiry/rules reject | Auth/error rõ, write bị giữ/chặn an toàn |
| Slow/offline/reconnect | Chặn mạng trước startup, nhập câu trả lời, phục hồi | Offline/cache label, không overwrite dữ liệu remote |
| Stale localStorage/IndexedDB | Seed missing/old fields/queued writes | Validation/quarantine; không xóa pending work |
| Storage/Firebase init failure | Fixture throw quota/SecurityError/cache init | Degraded/error rõ, không dataset empty giả |
| Extensions/tracking | So cấu hình từng yếu tố trên test profile | Network evidence xác nhận hoặc loại giả thuyết |

## Permanent remediation và acceptance

DATA-01 + SYNC-01 + AUTH-02/REL-01: server-hydration/UID epoch write gate, versioned persisted schema, explicit error/empty/offline UI, listener error handling, metadata-only diagnostics, non-destructive recovery. Dùng REG-04..11. Permanent fix chỉ được chấp nhận khi normal/InPrivate cùng user nhận cùng server data, cache cũ không đổi account thành empty, uninitialized/failed hydration không ghi hỏng server, auth resolved trước account operations, lỗi mạng/quyền khác empty, offline/reconnect và account switch không leak/loss, old build không corrupt schema, pending answers được giữ và regression root cause thực sự pass. Chưa đạt acceptance vì root cause/profile chưa xác minh.
