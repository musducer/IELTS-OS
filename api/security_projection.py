"""Pure, deterministic UID projections and refresh diffs; no cloud I/O."""
import copy
import hashlib
import json
from urllib.parse import quote

from api.student_read_model import public_exam


def _public_fields(row, fields):
    return {key: copy.deepcopy(row[key]) for key in fields if key in row}


def _scalar_fields(row, fields):
    return {key: row[key] for key in fields if key in row and
            (row[key] is None or isinstance(row[key], (str, int, float, bool)))}


def _rows(workspace, name):
    rows = workspace.get(name, [])
    if not isinstance(rows, list) or any(not isinstance(row, dict) for row in rows):
        raise ValueError(f'Invalid {name} snapshot')
    return rows


def _writing_draft_key(row):
    parts = [str(row.get(key) or '').strip().lower() for key in ('ownerEmail', 'quizId', 'attemptId')]
    if not all(parts):
        raise ValueError('Writing draft requires owner, quiz and attempt')
    return '__'.join(quote(part, safe="~!*'()-._") for part in parts)


def _public_quest_progress(row):
    safe = _scalar_fields(row, ('studentId', 'topicAssignmentId', 'currentNodeIndex',
        'totalAccumulatedScore', 'currentStreak', 'updatedAt'))
    for name in ('completedNodeIds', 'unlockedRewards'):
        values = row.get(name, [])
        if not isinstance(values, list) or any(not isinstance(value, str) for value in values):
            raise ValueError('Invalid Quest progress')
        safe[name] = copy.deepcopy(values)
    attempts = row.get('attempts', {})
    if not isinstance(attempts, dict) or any(not isinstance(items, list) or
            any(not isinstance(item, dict) for item in items) for items in attempts.values()):
        raise ValueError('Invalid Quest attempts')
    safe['attempts'] = {key: [_scalar_fields(item, ('id', 'resultId', 'score', 'totalQuestions',
        'percentage', 'passed', 'submittedAt', 'attemptCount')) for item in items]
        for key, items in attempts.items()}
    return safe


def build_plan(payload):
    workspace = payload.get('workspace')
    if not isinstance(workspace, dict) or not isinstance(workspace.get('students'), list):
        raise ValueError('A validated workspace snapshot is required')
    users = {}
    used_uids = set()
    for user in payload.get('users', []):
        email, uid = str(user.get('email') or '').strip().lower(), str(user.get('uid') or '')
        if not email or not uid or '/' in uid or uid in used_uids or email in users:
            raise ValueError('Ambiguous or invalid Auth mapping; migration stopped')
        users[email] = uid; used_uids.add(uid)
    documents = {}; seen = set(); student_ids = set(); quiz_ids = set()
    quizzes = payload.get('quizzes', workspace.get('quizzes', []))
    if not isinstance(quizzes, list): raise ValueError('Invalid quiz snapshot')
    for quiz in quizzes:
        qid = str(quiz.get('id') or '')
        if not qid or qid in ('.', '..') or '/' in qid or qid in quiz_ids:
            raise ValueError('Missing/duplicate quiz identity; migration stopped')
        audience = quiz.get('audience', 'ALL')
        if audience not in ('ALL', 'SPECIFIC'):
            raise ValueError('Unknown exam audience; migration stopped')
        targets = quiz.get('targetStudentIds', [])
        if audience == 'SPECIFIC' and (not isinstance(targets, list) or not targets):
            raise ValueError('Specific exam has no valid audience')
        quiz_ids.add(qid)
    for student in workspace['students']:
        email = str(student.get('email') or '').strip().lower()
        uid = users.get(email); sid = str(student.get('id') or '')
        if not uid or not sid or sid in ('.', '..') or '/' in sid or uid in seen or sid in student_ids:
            raise ValueError('Missing/duplicate student mapping; no partial plan produced')
        seen.add(uid); student_ids.add(sid)
        own = copy.deepcopy(student)
        own['ownerUid'] = uid
        documents[f'ielts_students/{uid}'] = {
            'schemaVersion': 1, 'ownerUid': uid, 'profile': own,
            'history': [r for r in workspace.get('history', []) if str(r.get('studentId')) == sid],
            'results': [],
        }
        for result in workspace.get('quizResults', []):
            if str(result.get('studentId')) != sid or result.get('hiddenFromStudent'): continue
            item = copy.deepcopy(result)
            if (item.get('writingGrading') or {}).get('status') != 'published':
                item.pop('writingGrading', None); item.pop('teacherFeedback', None)
            documents[f'ielts_students/{uid}']['results'].append(item)
        for quiz in quizzes:
            qid = str(quiz.get('id') or '')
            if not qid or '/' in qid: raise ValueError('Invalid quiz identity')
            if quiz.get('active') is not True: continue
            if quiz.get('audience') == 'SPECIFIC' and sid not in quiz.get('targetStudentIds', []): continue
            safe = public_exam(quiz)
            safe['ownerUid'] = uid; safe['schemaVersion'] = 1
            documents[f'ielts_students/{uid}/exam_content/{qid}'] = safe
    for record in [*_rows(workspace, 'history'), *_rows(workspace, 'quizResults')]:
        if str(record.get('studentId') or '') not in student_ids:
            raise ValueError('Orphan student record; migration stopped')
    assignments = _rows(workspace, 'topicAssignments')
    progress = _rows(workspace, 'questProgress')
    packages = _rows(workspace, 'realExamPackages')
    schedules = _rows(workspace, 'schedules')
    links = _rows(workspace, 'sharedLinks')
    gifts = _rows(workspace, 'giftCatalog')
    rewards = _rows(workspace, 'rewardMechanisms')
    live = payload.get('liveArena', {'sessions': []})
    if not isinstance(live, dict) or not isinstance(live.get('sessions'), list):
        raise ValueError('Invalid Live Arena snapshot')
    sessions = live['sessions']
    if any(not isinstance(row, dict) for row in sessions):
        raise ValueError('Invalid Live Arena session')
    assignment_ids = set()
    for row in assignments:
        assignment_id = str(row.get('id') or '')
        audience = row.get('audience', 'ALL')
        targets = row.get('targetStudentIds', [])
        if (not assignment_id or assignment_id in assignment_ids or audience not in ('ALL', 'SPECIFIC')
                or (audience == 'SPECIFIC' and (not isinstance(targets, list) or not targets
                                                or any(str(target) not in student_ids for target in targets)))
                or not isinstance(row.get('nodes', []), list)):
            raise ValueError('Invalid topic assignment audience')
        assignment_ids.add(assignment_id)
    package_ids = set()
    for row in packages:
        package_id = str(row.get('id') or '')
        targets = row.get('targetStudentIds', [])
        if (not package_id or '/' in package_id or package_id in ('.', '..') or package_id in package_ids
                or row.get('audience', 'ALL') not in ('ALL', 'SPECIFIC')
                or (row.get('audience') == 'SPECIFIC' and (not isinstance(targets, list) or not targets
                                                         or any(str(target) not in student_ids for target in targets)))
                or not isinstance(row.get('quizIds', []), list)):
            raise ValueError('Invalid real exam package audience')
        package_ids.add(package_id)
        documents[f'ielts_private_packages/{package_id}'] = copy.deepcopy(row)
    package_attempts = {(sid, package_id): set() for sid in student_ids for package_id in package_ids}
    for result in _rows(workspace, 'quizResults'):
        package_id = result.get('realExamPackageId')
        if not package_id:
            continue
        sid = str(result.get('studentId') or '')
        attempt_id = str(result.get('realExamAttemptId') or '').strip()
        if (str(package_id) not in package_ids or sid not in student_ids or not attempt_id):
            raise ValueError('Incomplete real exam attempt ownership')
        package_attempts[(sid, str(package_id))].add(attempt_id)
    for row in [*progress, *schedules, *sessions]:
        if str(row.get('studentId') or '') not in student_ids:
            raise ValueError('Orphan student feature record; migration stopped')
    for row in progress:
        if str(row.get('topicAssignmentId') or '') not in assignment_ids:
            raise ValueError('Orphan Quest progress; migration stopped')
    for row in links:
        audience = row.get('audience')
        if (audience not in ('TEACHERS', 'ALL_STUDENTS', 'SPECIFIC_STUDENT')
                or (audience == 'SPECIFIC_STUDENT' and str(row.get('targetStudentId') or '') not in student_ids)):
            raise ValueError('Invalid shared link audience')
    for student in workspace['students']:
        sid = str(student['id']); uid = users[str(student['email']).strip().lower()]
        doc = documents[f'ielts_students/{uid}']
        doc['packageAttemptCounts'] = {package_id: len(package_attempts[(sid, package_id)])
                                       for package_id in sorted(package_ids)}
        visible_assignments = [row for row in assignments if row.get('audience') != 'SPECIFIC'
                               or sid in row.get('targetStudentIds', [])]
        visible_packages = [row for row in packages if row.get('active') is True
                            and (row.get('audience') != 'SPECIFIC' or sid in row.get('targetStudentIds', []))]
        for row in visible_assignments:
            if any(not isinstance(node, dict) or f'ielts_students/{uid}/exam_content/{node.get("testId")}' not in documents
                   for node in row['nodes']):
                raise ValueError('Quest references an unavailable exam')
        for row in visible_packages:
            if any(f'ielts_students/{uid}/exam_content/{qid}' not in documents for qid in row['quizIds']):
                raise ValueError('Package references an unavailable exam')
        doc['topicAssignments'] = []
        for row in visible_assignments:
            safe = _scalar_fields(row, ('id', 'title', 'topicCategory', 'description', 'openDate',
                'closeDate', 'audience', 'createdAt', 'updatedAt'))
            safe['nodes'] = [_scalar_fields(node, ('id', 'testId', 'title', 'description', 'openDate',
                'closeDate', 'passingThresholdPercent', 'mode', 'timeLimitMinutes', 'questionCount'))
                for node in row['nodes']]
            safe['rewards'] = [_scalar_fields(reward, ('id', 'type', 'targetValue', 'rewardType',
                'rewardValue', 'rewardQuantity', 'description')) for reward in row.get('rewards', [])]
            doc['topicAssignments'].append(safe)
        visible_ids = {row['id'] for row in visible_assignments}
        doc['questProgress'] = [_public_quest_progress(row) for row in progress if str(row['studentId']) == sid
                                and str(row['topicAssignmentId']) in visible_ids]
        doc['realExamPackages'] = [_public_fields(row, ('id', 'title', 'active', 'mode', 'quizIds',
            'audience', 'scheduledStart', 'scheduledEnd', 'maxAttempts', 'createdAt', 'updatedAt'))
            for row in visible_packages]
        doc['schedules'] = []
        for row in schedules:
            if str(row['studentId']) != sid:
                continue
            safe = _scalar_fields(row, ('id', 'date', 'time', 'teacher', 'studentId',
                'studentName', 'subject', 'location', 'duration', 'status', 'lessonContent'))
            materials = row.get('materials', [])
            if not isinstance(materials, list) or any(not isinstance(item, dict) for item in materials):
                raise ValueError('Invalid schedule materials')
            safe['materials'] = [_scalar_fields(item, ('id', 'url', 'label')) for item in materials]
            doc['schedules'].append(safe)
        doc['sharedLinks'] = [_public_fields(row, ('id', 'title', 'url', 'date', 'audience')) for row in links
                              if row['audience'] == 'ALL_STUDENTS'
                              or (row['audience'] == 'SPECIFIC_STUDENT' and str(row['targetStudentId']) == sid)]
        doc['giftCatalog'] = [_scalar_fields(row, ('id', 'name', 'details', 'kind', 'group', 'price', 'enabled', 'updatedAt')) for row in gifts]
        doc['rewardMechanisms'] = [_scalar_fields(row, ('id', 'name', 'event', 'coins', 'enabled', 'updatedAt')) for row in rewards]
        doc['announcement'] = str(workspace.get('announcement') or '')
        doc['liveSessions'] = [_public_fields(row, ('id', 'studentId', 'quizId', 'quizTitle', 'answeredCount',
            'totalQ', 'lastUpdate', 'isCheating', 'progressPct')) for row in sessions if str(row['studentId']) == sid]
    for quiz in quizzes:
        qid = str(quiz.get('id') or '')
        if not qid or '/' in qid: raise ValueError('Invalid quiz identity')
        if quiz.get('audience') == 'SPECIFIC' and any(str(target) not in student_ids for target in quiz['targetStudentIds']):
            raise ValueError('Unknown exam audience member; migration stopped')
        documents[f'ielts_private_exams/{qid}'] = copy.deepcopy(quiz)
    for collection, rows in [('writingDrafts', payload.get('drafts', [])), ('cards', payload.get('vocabulary', []))]:
        for row in rows:
            uid = users.get(str(row.get('ownerEmail') or '').strip().lower())
            key = _writing_draft_key(row) if collection == 'writingDrafts' else str(row.get('id') or '')
            if collection == 'writingDrafts' and row.get('id') and row['id'] != key:
                raise ValueError('Writing draft identity does not match composite key')
            if not uid or uid not in seen or not key or key in ('.', '..') or '/' in key:
                raise ValueError('Missing draft/vocabulary ownership; migration stopped')
            destination = f'ielts_students/{uid}/{collection}/{key}'
            if destination in documents:
                raise ValueError('Duplicate destination; migration stopped')
            documents[destination] = {**copy.deepcopy(row), 'ownerUid': uid}
    canonical = json.dumps(documents, sort_keys=True, ensure_ascii=False, separators=(',', ':'))
    return {'schemaVersion': 1, 'sourceSha256': hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest(),
            'planSha256': hashlib.sha256(canonical.encode()).hexdigest(), 'counts': {'students': len(seen), 'quizzes': len(quizzes), 'documents': len(documents)},
            'documents': documents, 'deletes': []}


def build_refresh_plan(payload, existing_documents):
    """Compute replacement/tombstone writes from a trusted snapshot; performs no I/O.

    `payload['users']` must be a fresh Admin Auth export. The caller must verify
    the teacher claim and collect a consistent workspace/catalog snapshot.
    """
    if not isinstance(existing_documents, dict):
        raise ValueError('Existing student document snapshot is required')
    desired = build_plan(payload)
    replacements = dict(desired['documents'])
    stale_exams = []
    stale_students = []
    for path, row in existing_documents.items():
        if not isinstance(path, str) or not isinstance(row, dict):
            raise ValueError('Invalid existing document snapshot')
        parts = path.split('/')
        if len(parts) < 2 or parts[0] != 'ielts_students':
            continue
        uid = parts[1]
        if row.get('ownerUid') != uid:
            raise ValueError('Existing student ownership mismatch')
        if len(parts) == 2 and path not in replacements:
            stale_students.append(path)
            replacements[path] = {'schemaVersion': 0, 'ownerUid': uid, 'revoked': True}
        elif len(parts) == 4 and parts[2] == 'exam_content' and path not in replacements:
            stale_exams.append(path)
            replacements[path] = {'schemaVersion': 1, 'ownerUid': uid, 'active': False, 'revoked': True}
    writes = {path: row for path, row in replacements.items() if existing_documents.get(path) != row}
    canonical = json.dumps(writes, sort_keys=True, ensure_ascii=False, separators=(',', ':'))
    return {'sourceSha256': desired['sourceSha256'], 'planSha256': desired['planSha256'],
            'refreshSha256': hashlib.sha256(canonical.encode()).hexdigest(),
            'writes': writes, 'staleExamContentIds': sorted(stale_exams),
            'staleStudentIds': sorted(stale_students)}


