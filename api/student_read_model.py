"""Build a student view from UID-owned data and current teacher exam metadata."""
from copy import deepcopy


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
    'mapSlots', 'diagramImageMode', 'diagramImageAspectRatio', 'diagramMaxWidth',
    'diagramImageBounds', 'diagramBoxes', 'diagramTextBoxes', 'anchor', 'html',
}

PUBLIC_EXAM_METADATA_FIELDS = {
    'id', 'title', 'type', 'timeLimit', 'maxAttempts', 'active', 'practiceMode',
    'deliveryMode', 'audience', 'scheduledStart', 'scheduledEnd', 'tag',
    'isSEBRequired', 'folder', 'label', 'name', 'order',
}


class StudentViewNotReady(Exception):
    pass


def public_exam(value):
    if isinstance(value, list):
        return [public_exam(item) for item in value]
    if not isinstance(value, dict):
        return value
    safe = {}
    for key, item in value.items():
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
    for exam_snapshot in database.document('ielts_workspace/trung_linh_data').collection('quizzes').stream():
        live = exam_snapshot.to_dict() or {}
        exam_id = live.get('id')
        if not isinstance(exam_id, str) or not exam_id or '/' in exam_id:
            continue
        is_standalone_active = live.get('active') is True
        in_quest = exam_id in quest_quiz_ids
        in_package = exam_id in package_quiz_ids
        if not is_standalone_active and not in_quest and not in_package:
            continue
        if is_standalone_active:
            audience = live.get('audience', 'ALL')
            targets = live.get('targetStudentIds', [])
            if (audience not in ('ALL', 'SPECIFIC') or
                    (audience == 'SPECIFIC' and
                     (not isinstance(targets, list) or student_id not in targets))):
                if not in_quest and not in_package:
                    continue
        if (not is_standalone_active and in_package and not in_quest) or live.get('passcode') or live.get('scheduledStart') or live.get('scheduledEnd'):
            exams.append({**{key: deepcopy(value) for key, value in live.items()
                             if key in PUBLIC_EXAM_METADATA_FIELDS}, 'contentLocked': True})
        else:
            exams.append(public_exam(live))
    results = []
    for item in source_results:
        if not isinstance(item, dict) or item.get('hiddenFromStudent'):
            continue
        safe = deepcopy(item)
        if (safe.get('writingGrading') or {}).get('status') != 'published':
            safe.pop('writingGrading', None)
            safe.pop('teacherFeedback', None)
        results.append(safe)
    return {
        'schemaVersion': 1,
        'uid': uid,
        'profile': deepcopy(row['profile']),
        'history': deepcopy(history),
        'results': results,
        'exams': sorted(exams, key=lambda exam: str(exam.get('id', ''))),
        **{key: deepcopy(row.get(key, [])) for key in feature_lists},
        'announcement': str(row.get('announcement') or ''),
    }
