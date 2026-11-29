"""Offline, deterministic migration planner. Never connects to Firebase or deletes a record.

Input: {workspace, quizzes, users:[{uid,email}], drafts:[], vocabulary:[]}.
Output is sensitive: keep the plan outside Git. Default stdout contains counts/digest only.
The plan is NOT a deployed student-access API; activate rules only after client integration.
"""
import argparse
import copy
import hashlib
import json
from pathlib import Path


PUBLIC_EXAM_FIELDS = {
    'id', 'title', 'type', 'timeLimit', 'maxAttempts', 'questions', 'sections', 'writingTasks',
    'active', 'passage', 'images', 'audioUrl', 'audioMode', 'practiceMode', 'deliveryMode',
    'examPolicy', 'audience', 'targetStudentIds', 'scheduledStart', 'scheduledEnd', 'tag',
    'isSEBRequired', 'folder', 'allowWritingSandbox', 'label', 'name', 'order', 'passageIndex',
    'text', 'options', 'instruction', 'instructions', 'groupContext', 'groupId', 'subType',
    'categoryId', 'leftTitle', 'rightTitle', 'mapImageUrl', 'groupImageUrl', 'diagramImageUrl',
    'imageUrl', 'diagram', 'slots', 'flowSteps', 'flowTitle', 'flowLines', 'headingOptions',
    'headings', 'headingMap', 'prompt', 'mediaUrl', 'taskNumber', 'minimumWords',
    'recommendedMinutes', 'isPractice', 'runs', 'bold', 'italic', 'underline', 'alignment',
    'list_item', 'x', 'y', 'width', 'height', 'w', 'h', 'targetX', 'targetY', 'imageAspectRatio',
    'imageMode', 'boxes', 'blankIds', 'mode', 'image', 'url',
}


def public_exam(value):
    if isinstance(value, list): return [public_exam(item) for item in value]
    if not isinstance(value, dict): return value
    # Read models use an allow-list: newly added private fields stay private by default.
    return {k: public_exam(v) for k, v in value.items() if k in PUBLIC_EXAM_FIELDS}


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
        if not qid or '/' in qid or qid in quiz_ids:
            raise ValueError('Missing/duplicate quiz identity; migration stopped')
        quiz_ids.add(qid)
    for student in workspace['students']:
        email = str(student.get('email') or '').strip().lower()
        uid = users.get(email); sid = str(student.get('id') or '')
        if not uid or not sid or uid in seen or sid in student_ids:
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
    for quiz in quizzes:
        qid = str(quiz.get('id') or '')
        if not qid or '/' in qid: raise ValueError('Invalid quiz identity')
        documents[f'ielts_private_exams/{qid}'] = copy.deepcopy(quiz)
    for collection, rows in [('writingDrafts', payload.get('drafts', [])), ('cards', payload.get('vocabulary', []))]:
        for row in rows:
            uid = users.get(str(row.get('ownerEmail') or '').strip().lower())
            key = str(row.get('id') or row.get('attemptId') or '')
            if not uid or not key or '/' in key: raise ValueError('Missing draft/vocabulary ownership; migration stopped')
            destination = f'ielts_students/{uid}/{collection}/{key}'
            if destination in documents:
                raise ValueError('Duplicate destination; migration stopped')
            documents[destination] = {**copy.deepcopy(row), 'ownerUid': uid}
    canonical = json.dumps(documents, sort_keys=True, ensure_ascii=False, separators=(',', ':'))
    return {'schemaVersion': 1, 'sourceSha256': hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest(),
            'planSha256': hashlib.sha256(canonical.encode()).hexdigest(), 'counts': {'students': len(seen), 'quizzes': len(quizzes), 'documents': len(documents)},
            'documents': documents, 'deletes': []}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--input', required=True)
    parser.add_argument('--output', required=True)
    args = parser.parse_args()
    target = Path(args.output)
    if target.exists(): parser.error('Output exists; never overwrite a previous plan/backup')
    plan = build_plan(json.loads(Path(args.input).read_text(encoding='utf-8')))
    target.write_text(json.dumps(plan, ensure_ascii=False, indent=2), encoding='utf-8')
    print(json.dumps({'counts': plan['counts'], 'planSha256': plan['planSha256'], 'cloudWrites': 0, 'deletes': 0}))


if __name__ == '__main__': main()
