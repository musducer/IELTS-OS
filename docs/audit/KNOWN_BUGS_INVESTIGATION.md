# Known bugs investigation — 11 December 2026

## Flow-chart highlighting

The reported screenshot shows layout movement and a detached arrow after selecting across chart nodes. The old `processSelection` required `range.commonAncestorContainer` to be inside one `.highlightable-content`; a selection spanning chart nodes has the chart panel as common ancestor and was discarded. This is **code verified**. The exact cause of the screenshot's arrow movement remains **unverified** without the original DOCX rendered locally.

`src/selectionHighlight.ts` now segments selected text within eligible annotation regions, excluding controls, dropzones, arrows and hidden decorations. The selection menu persists every segment to its own source field. `tests/test_flowchart_selection_browser.py` verifies two regions, bold text, unchanged arrow/input node identity and order, retained answer value, and restored highlight after serialization. Existing annotation tests exercise overlap, deletion, colors and legacy markup. Pixel geometry against the reported DOCX remains a staging check.

## Exam Builder false unsaved status

The editor saved `withDeliveryMode(normalizeQuizManualExplanations(draft))`, then copied only revision/timestamp to the unnormalized draft and compared it with normalized saved JSON. Legacy exams missing defaults immediately appeared dirty. `_showSettings` also counted as a content edit. Save acknowledgement reset dirty even if newer edits arrived.

`src/examEditorState.ts` compares semantic content without UI-only fields or server metadata. Both save paths use the acknowledged persisted revision as baseline and retain edits made during save. `tests/test_exam_editor_state.cjs` checks legacy normalization, settings, clean save and newer edits. Network failure, rapid repeated save, switching exams and navigation warnings still require a teacher browser test; no Firestore write was made by this audit.

## Edge normal-profile zero-data report

Follow-up code review found a concrete false-empty path: `applyWorkspaceSnapshot` accepted a shape-valid but empty cache snapshot before the server answered. `src/workspaceCacheGate.ts` now holds that state, shows a retryable error if the server has not confirmed after six seconds, and retains nonempty offline cache. Its unit regression covers cache-empty to server confirmation. This mitigates the display path but does not prove the original Edge incident had this cause; no user browser storage was cleared.

The earlier [incident report](INCIDENT_EDGE_ZERO_DATA.md) records normal Edge showing zero data while InPrivate shows data. Its root cause is **NOT VERIFIED** in the current checkout. The audit did not clear storage, disable service workers, or run a live write to force a result. The safe reproduction is: record build identifier, account UID and role; export protected metadata about pending local work; compare normal/InPrivate network responses, Auth state, Firestore permission errors, IndexedDB and service worker version; reload only after pending work is preserved; observe whether the zero state is a failed load presented as empty. Do not write from a zero-data view until the origin of that state is known. An instrumented readiness/error state and controlled staging account are needed to close OPS-02.
