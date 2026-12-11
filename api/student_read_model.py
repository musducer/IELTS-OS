"""Build a student view from UID-owned data and current teacher exam metadata."""
from copy import deepcopy
import threading
import time
try:
    from api.question_counting import scoring_unit_count, scoring_unit_weight, scoring_questions_with_section_boundaries
except ImportError:
    from question_counting import scoring_unit_count, scoring_unit_weight, scoring_questions_with_section_boundaries


# Explicit exam allow-list. Unknown fields, including future grading metadata, stay private.
PUBLIC_EXAM_FIELDS = {
    'id', 'title', 'type', 'timeLimit', 'maxAttempts', 'questions', 'sections', 'writingTasks',
    'active', 'passage', 'images', 'audioUrl', 'audioMode', 'practiceMode', 'deliveryMode',
    'examPolicy', 'audience', 'scheduledStart', 'scheduledEnd', 'tag',
    'isSEBRequired', 'folder', 'allowWritingSandbox', 'label', 'name', 'order', 'passageIndex',
    'text', 'options', 'instruction', 'instructions', 'groupContext', 'groupId', 'subType',
    'categoryId', 'leftTitle', 'rightTitle', 'mapImageUrl', 'groupImageUrl', 'diagramImageUrl',
    'imageUrl', 'diagram', 'slots', 'flowSteps', 'flowTitle', 'flowLines', 'headingOptions',
    'headings', 'headingMap', 'prompt', 'mediaUrl', 'taskNumber', 'minimumWords',
    'recommendedMinutes', 'isPractice', 'runs', 'bold', 'italic', 'underline', 'alignment',
    'list_item', 'x', 'y', 'width', 'height', 'w', 'h', 'targetX', 'targetY', 'imageAspectRatio',
    'imageMode', 'boxes', 'blankIds', 'mode', 'image', 'url', 'questionNumber',
    'mapSlots', 'scoringUnitCount', 'diagramImageMode', 'diagramImageAspectRatio', 'diagramMaxWidth',
    'diagramImageBounds', 'diagramBoxes', 'diagramTextBoxes', 'anchor', 'html',
}

PUBLIC_EXAM_METADATA_FIELDS = {
    'id', 'title', 'type', 'timeLimit', 'maxAttempts', 'active', 'practiceMode',
    'deliveryMode', 'examPolicy', 'audience', 'scheduledStart', 'scheduledEnd', 'tag',
    'isSEBRequired', 'folder', 'label', 'name', 'order', 'audioUrl', 'audioMode',
    'allowWritingSandbox',
}

_QUIZ_CATALOG_TTL_SECONDS = 5.0
_QUIZ_CATALOG_LOCK = threading.Lock()
_QUIZ_CATALOG_CACHE = {}


def invalidate_quiz_catalog_cache():
    with _QUIZ_CATALOG_LOCK:
        _QUIZ_CATALOG_CACHE.clear()


def _quiz_question_count(live):
    questions = live.get('questions')
    if isinstance(questions, list) and questions:
        return scoring_unit_count(scoring_questions_with_section_boundaries(live))
    sections = live.get('sections')
    if isinstance(sections, list) and sections:
        total = sum(scoring_unit_count(sec.get('questions') or []) for sec in sections if isinstance(sec, dict))
        if total:
            return total
    writing_tasks = live.get('writingTasks')
    if isinstance(writing_tasks, list) and writing_tasks:
        return len(writing_tasks)
    return 0


def _quiz_category_breakdown(live):
    counts = {}
    items = live.get('questions') if isinstance(live.get('questions'), list) else []
    if not items and isinstance(live.get('sections'), list):
        items = [q for sec in live['sections'] if isinstance(sec, dict) for q in (sec.get('questions') or [])]
    for q in items:
        if not isinstance(q, dict):
            continue
        cid = q.get('categoryId')
        if isinstance(cid, str) and cid:
            counts[cid] = counts.get(cid, 0) + scoring_unit_weight(q)
    return [{'categoryId': cid, 'label': cid, 'questionCount': count} for cid, count in counts.items()]


def _load_quiz_catalog_entries(database):
    cache_key = id(database)
    now = time.monotonic()
    with _QUIZ_CATALOG_LOCK:
        cached = _QUIZ_CATALOG_CACHE.get(cache_key)
        if cached and (now - cached[0]) < _QUIZ_CATALOG_TTL_SECONDS:
            return cached[1]
    entries = []
    for exam_snapshot in database.document('ielts_workspace/trung_linh_data').collection('quizzes').stream():
        live = exam_snapshot.to_dict() or {}
        exam_id = live.get('id')
        if not isinstance(exam_id, str) or not exam_id or '/' in exam_id:
            continue
        meta = {key: deepcopy(value) for key, value in live.items() if key in PUBLIC_EXAM_METADATA_FIELDS}
        meta['questionCount'] = _quiz_question_count(live)
        meta['passcodeRequired'] = bool(live.get('passcode'))
        meta['contentDeferred'] = True
        breakdown = _quiz_category_breakdown(live)
        if breakdown:
            meta['categoryBreakdown'] = breakdown
        entries.append({
            'id': exam_id,
            'active': live.get('active') is True,
            'audience': str(live.get('audience') or 'ALL'),
            'targetStudentIds': [str(t) for t in (live.get('targetStudentIds') or []) if t is not None] if isinstance(live.get('targetStudentIds'), list) else [],
            'hasScheduleOrPasscode': bool(live.get('passcode') or live.get('scheduledStart') or live.get('scheduledEnd')),
            'meta': meta,
        })
    with _QUIZ_CATALOG_LOCK:
        _QUIZ_CATALOG_CACHE[cache_key] = (now, entries)
    return entries


class StudentViewNotReady(Exception):
    pass


def public_exam(value):
    if isinstance(value, list):
        return [public_exam(item) for item in value]
    if not isinstance(value, dict):
        return value
    safe = {}
    if value.get('type') == 'CHOICE_MULTIPLE' and 'correctAnswer' in value:
        # Expose only the number of selectable scoring units, never the answer key.
        safe['scoringUnitCount'] = scoring_unit_weight(value)
    for key, item in value.items():
        if key == 'scoringUnitCount' and 'correctAnswer' in value:
            continue
        if key not in PUBLIC_EXAM_FIELDS:
            continue
        if key in {'mapSlots', 'diagramBoxes'} and isinstance(item, dict):
            # Dynamic question numbers are presentation indexes, not answer keys.
            safe[key] = {str(number): public_exam(slot) for number, slot in item.items()
                         if str(number).isdigit() and isinstance(slot, dict)}
        else:
            safe[key] = public_exam(item)
    return safe


def student_bootstrap(database, uid):
    if not uid or '/' in uid:
        raise StudentViewNotReady('Invalid authenticated identity')
    root = database.document(f'ielts_students/{uid}')
    snapshot = root.get()
    if not snapshot.exists:
        raise StudentViewNotReady('Student data migration is not ready')
    row = snapshot.to_dict() or {}
    if row.get('schemaVersion') != 1 or row.get('ownerUid') != uid or not isinstance(row.get('profile'), dict):
        raise StudentViewNotReady('Student data migration is invalid')
    student_id = str(row['profile'].get('id') or '')
    history = row.get('history', [])
    source_results = row.get('results', [])
    feature_lists = ('schedules', 'sharedLinks', 'topicAssignments', 'questProgress',
                     'realExamPackages', 'giftCatalog', 'rewardMechanisms', 'liveSessions')
    if (not student_id or not isinstance(history, list) or not isinstance(source_results, list)
            or any(not isinstance(item, dict) or str(item.get('studentId') or '') != student_id
                   for item in [*history, *source_results])
            or any(not isinstance(row.get(key, []), list) or
                   any(not isinstance(item, dict) for item in row.get(key, []))
                   for key in feature_lists)
            or any(str(item.get('studentId') or '') != student_id
                   for key in ('schedules', 'questProgress', 'liveSessions') for item in row.get(key, []))):
        raise StudentViewNotReady('Student data ownership is invalid')
    quest_quiz_ids = {
        str(node.get('testId') or '')
        for assignment in (row.get('topicAssignments') or []) if isinstance(assignment, dict)
        for node in (assignment.get('nodes') or []) if isinstance(node, dict) and node.get('testId')
    }
    package_quiz_ids = {
        str(qid)
        for pkg in (row.get('realExamPackages') or []) if isinstance(pkg, dict) and pkg.get('active') is True
        for qid in (pkg.get('quizIds') or []) if qid
    }
    exams = []
    for entry in _load_quiz_catalog_entries(database):
        exam_id = entry['id']
        is_standalone_active = entry['active']
        in_quest = exam_id in quest_quiz_ids
        in_package = exam_id in package_quiz_ids
        if not is_standalone_active and not in_quest and not in_package:
            continue
        if is_standalone_active:
            audience = entry['audience']
            targets = entry['targetStudentIds']
            if (audience not in ('ALL', 'SPECIFIC') or
                    (audience == 'SPECIFIC' and student_id not in targets)):
                if not in_quest and not in_package:
                    continue
        meta = deepcopy(entry['meta'])
        if entry['audience'] == 'SPECIFIC' and student_id in entry['targetStudentIds']:
            meta['targetStudentIds'] = [student_id]
        if (not is_standalone_active and in_package and not in_quest) or entry['hasScheduleOrPasscode']:
            meta['contentLocked'] = True
        exams.append(meta)
    results = []
    for item in source_results:
        if not isinstance(item, dict) or item.get('hiddenFromStudent'):
            continue
        safe = deepcopy(item)
        if (safe.get('writingGrading') or {}).get('status') != 'published':
            safe.pop('writingGrading', None)
            safe.pop('teacherFeedback', None)
        results.append(safe)
    projected_features = {key: deepcopy(row.get(key, [])) for key in feature_lists}
    for key in ('topicAssignments', 'realExamPackages'):
        for item in projected_features.get(key, []):
            if isinstance(item, dict) and item.get('audience') == 'SPECIFIC':
                item['targetStudentIds'] = [student_id]
    for item in projected_features.get('sharedLinks', []):
        if isinstance(item, dict) and item.get('audience') == 'SPECIFIC_STUDENT':
            item['targetStudentId'] = student_id
    return {
        'schemaVersion': 1,
        'uid': uid,
        'profile': deepcopy(row['profile']),
        'history': deepcopy(history),
        'results': results,
        'exams': sorted(exams, key=lambda exam: str(exam.get('id', ''))),
        **projected_features,
        'announcement': str(row.get('announcement') or ''),
    }
