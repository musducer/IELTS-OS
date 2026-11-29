"""Read only token-UID-scoped migration data; never fall back to shared workspace."""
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
    'imageMode', 'boxes', 'blankIds', 'mode', 'image', 'url',
}


class StudentViewNotReady(Exception):
    pass


def public_exam(value):
    if isinstance(value, list):
        return [public_exam(item) for item in value]
    if not isinstance(value, dict):
        return value
    return {key: public_exam(item) for key, item in value.items() if key in PUBLIC_EXAM_FIELDS}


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
    exams = []
    for exam_snapshot in root.collection('exam_content').stream():
        item = exam_snapshot.to_dict() or {}
        if item.get('ownerUid') != uid or item.get('active') is not True:
            continue
        exams.append(public_exam(item))
    results = []
    for item in row.get('results', []):
        if not isinstance(item, dict) or item.get('hiddenFromStudent'):
            continue
        safe = deepcopy(item)
        if (safe.get('writingGrading') or {}).get('status') != 'published':
            safe.pop('writingGrading', None)
            safe.pop('teacherFeedback', None)
        results.append(safe)
    return {
        'schemaVersion': 1,
        'profile': deepcopy(row['profile']),
        'history': deepcopy(row.get('history', [])),
        'results': results,
        'exams': sorted(exams, key=lambda exam: str(exam.get('id', ''))),
    }
