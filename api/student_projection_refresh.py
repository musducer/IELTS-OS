"""Trusted Admin refresh of teacher-owned UID projections.

Call only after verifying a teacher ID token. This module also rechecks the
custom claim through Admin Auth. No browser-supplied UID or mapping is used.
"""
import hashlib
import json

from api.security_projection import build_refresh_plan


class ProjectionRefreshError(ValueError):
    pass


CONTENT_FIELDS = ('topicAssignments', 'realExamPackages', 'schedules', 'sharedLinks',
                  'giftCatalog', 'rewardMechanisms', 'announcement')
TEACHER_PROFILE_FIELDS = ('name', 'phone', 'rate', 'target', 'cefr', 'email',
                          'isPinned', 'privateMessage', 'dob', 'debtMessage')


def _merge_teacher_result_updates(old_results, new_results):
    if not isinstance(old_results, list) or not isinstance(new_results, list) or not new_results:
        return old_results
    new_by_id = {str(item.get('id') or ''): item for item in new_results if isinstance(item, dict) and item.get('id')}
    if not new_by_id:
        return old_results
    merged = []
    seen = set()
    for item in old_results:
        if not isinstance(item, dict):
            merged.append(item)
            continue
        rid = str(item.get('id') or '')
        seen.add(rid)
        teacher_item = new_by_id.get(rid)
        if not teacher_item:
            merged.append(item)
            continue
        updated = dict(item)
        if (teacher_item.get('writingGrading') or {}).get('status') == 'published':
            updated['writingGrading'] = teacher_item['writingGrading']
        if 'teacherFeedback' in teacher_item and teacher_item['teacherFeedback']:
            updated['teacherFeedback'] = teacher_item['teacherFeedback']
        if teacher_item.get('hiddenFromStudent') is False and updated.get('hiddenFromStudent') is True:
            updated['hiddenFromStudent'] = False
        merged.append(updated)
    for rid, teacher_item in new_by_id.items():
        if rid not in seen:
            merged.append(teacher_item)
    return merged


def _digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def _auth_mapping(auth_client, students):
    users = []
    emails, uids = set(), set()
    for student in students:
        if not isinstance(student, dict):
            raise ProjectionRefreshError('Invalid student snapshot')
        email = str(student.get('email') or '').strip().lower()
        if not email or email in emails:
            raise ProjectionRefreshError('Ambiguous student email mapping')
        try:
            user = auth_client.get_user_by_email(email)
        except Exception as exc:
            raise ProjectionRefreshError('Missing Auth mapping') from exc
        uid = str(getattr(user, 'uid', '') or '')
        actual_email = str(getattr(user, 'email', '') or '').strip().lower()
        if not uid or '/' in uid or uid in uids or actual_email != email:
            raise ProjectionRefreshError('Ambiguous Auth UID mapping')
        users.append({'email': email, 'uid': uid})
        emails.add(email); uids.add(uid)
    return users


def _stream_documents(collection, transaction):
    return {snapshot.reference.path: snapshot.to_dict() or {}
            for snapshot in collection.stream(transaction=transaction)}


def _sanitize_live_snapshot(workspace, quizzes):
    """Filter out archived records of previously deleted students so live refreshes stay resilient."""
    students = workspace.get('students') if isinstance(workspace.get('students'), list) else []
    active_sids = {str(s.get('id') or '') for s in students if isinstance(s, dict) and s.get('id')}

    clean_quizzes = []
    for q in quizzes:
        if not isinstance(q, dict):
            continue
        if q.get('audience') == 'SPECIFIC':
            targets = [t for t in (q.get('targetStudentIds') or []) if str(t) in active_sids]
            if not targets:
                continue
            q = {**q, 'targetStudentIds': targets}
        clean_quizzes.append(q)

    active_qids = {str(q.get('id') or '') for q in clean_quizzes}
    clean_assignments = []
    for a in (workspace.get('topicAssignments') or []):
        if not isinstance(a, dict) or not a.get('id'):
            continue
        if a.get('audience') == 'SPECIFIC':
            targets = [t for t in (a.get('targetStudentIds') or []) if str(t) in active_sids]
            if not targets:
                continue
            a = {**a, 'targetStudentIds': targets}
        if any(not isinstance(n, dict) or str(n.get('testId') or '') not in active_qids for n in (a.get('nodes') or [])):
            continue
        clean_assignments.append(a)
    active_aids = {str(a['id']) for a in clean_assignments}

    clean_packages = []
    for p in (workspace.get('realExamPackages') or []):
        if not isinstance(p, dict) or not p.get('id'):
            continue
        if p.get('audience') == 'SPECIFIC':
            targets = [t for t in (p.get('targetStudentIds') or []) if str(t) in active_sids]
            if not targets:
                continue
            p = {**p, 'targetStudentIds': targets}
        if any(str(qid) not in active_qids for qid in (p.get('quizIds') or [])):
            continue
        clean_packages.append(p)
    active_pids = {str(p['id']) for p in clean_packages}

    clean_results = []
    for r in (workspace.get('quizResults') or []):
        if not isinstance(r, dict) or str(r.get('studentId') or '') not in active_sids:
            continue
        pkg_id = r.get('realExamPackageId')
        if pkg_id and (str(pkg_id) not in active_pids or not str(r.get('realExamAttemptId') or '').strip()):
            r = {k: v for k, v in r.items() if k != 'realExamPackageId'}
        clean_results.append(r)

    clean_links = []
    for l in (workspace.get('sharedLinks') or []):
        if not isinstance(l, dict):
            continue
        aud = l.get('audience')
        if aud not in ('TEACHERS', 'ALL_STUDENTS', 'SPECIFIC_STUDENT'):
            continue
        if aud == 'SPECIFIC_STUDENT' and str(l.get('targetStudentId') or '') not in active_sids:
            continue
        clean_links.append(l)

    clean_ws = {
        **workspace,
        'history': [r for r in (workspace.get('history') or []) if isinstance(r, dict) and str(r.get('studentId') or '') in active_sids],
        'quizResults': clean_results,
        'schedules': [r for r in (workspace.get('schedules') or []) if isinstance(r, dict) and str(r.get('studentId') or '') in active_sids],
        'topicAssignments': clean_assignments,
        'questProgress': [r for r in (workspace.get('questProgress') or []) if isinstance(r, dict)
                          and str(r.get('studentId') or '') in active_sids
                          and str(r.get('topicAssignmentId') or '') in active_aids],
        'realExamPackages': clean_packages,
        'sharedLinks': clean_links,
    }
    # Quest nodes and Real Exam Packages legitimately reference container-only quizzes (active=False in Exam Room).
    container_qids = (
        {str(n.get('testId') or '') for a in clean_assignments for n in (a.get('nodes') or []) if isinstance(n, dict) and n.get('testId')}
        | {str(qid) for p in clean_packages for qid in (p.get('quizIds') or []) if qid}
    )
    if container_qids:
        clean_quizzes = [
            {**q, 'active': True, 'audience': 'ALL', 'targetStudentIds': []}
            if str(q.get('id') or '') in container_qids else q
            for q in clean_quizzes
        ]
    return clean_ws, clean_quizzes


def refresh_student_projections(database, auth_client, teacher_uid, *, max_writes=400, include_exam_copies=True):
    """Refresh one consistent Firestore snapshot in a bounded Admin transaction.

    Existing roots receive only teacher-owned content fields. Profile, results,
    history, Quest progress, attempts, rewards, receipts, drafts and cards stay
    server-owned. Stale exam documents are replaced with tombstones, not deleted.
    """
    if not teacher_uid or '/' in teacher_uid:
        raise ProjectionRefreshError('Invalid teacher identity')
    try:
        teacher = auth_client.get_user(teacher_uid)
    except Exception as exc:
        raise ProjectionRefreshError('Teacher Auth lookup failed') from exc
    if getattr(teacher, 'uid', None) != teacher_uid or (getattr(teacher, 'custom_claims', None) or {}).get('teacher') is not True:
        raise ProjectionRefreshError('Teacher claim required')

    workspace_ref = database.document('ielts_workspace/trung_linh_data')
    initial = workspace_ref.get()
    if not initial.exists or not isinstance(initial.to_dict(), dict):
        raise ProjectionRefreshError('Workspace snapshot missing')
    initial_workspace = initial.to_dict()
    students = initial_workspace.get('students')
    if not isinstance(students, list):
        raise ProjectionRefreshError('Student snapshot missing')
    users = _auth_mapping(auth_client, students)

    transaction = database.transaction()
    if hasattr(transaction, '_begin') and not getattr(transaction, '_id', None):
        transaction._begin()
    try:
        current = workspace_ref.get(transaction=transaction)
        if not current.exists or _digest(current.to_dict()) != _digest(initial_workspace):
            raise ProjectionRefreshError('Workspace changed during Auth mapping')
        catalog = list(workspace_ref.collection('quizzes').stream(transaction=transaction))
        quizzes = []
        for snapshot in catalog:
            item = snapshot.to_dict()
            if not isinstance(item, dict) or str(item.get('id') or '') != snapshot.id:
                raise ProjectionRefreshError('Invalid quiz catalog document')
            quizzes.append(item)
        if not quizzes and initial_workspace.get('quizzes'):
            raise ProjectionRefreshError('Quiz catalog snapshot incomplete')
        roots = list(database.collection('ielts_students').stream(transaction=transaction))
        existing = {snapshot.reference.path: snapshot.to_dict() or {} for snapshot in roots}
        write_exam_copies = bool(include_exam_copies) and len(quizzes) <= 20
        if write_exam_copies:
            for root in roots:
                existing.update(_stream_documents(database.document(root.reference.path).collection('exam_content'), transaction))
            existing.update(_stream_documents(database.collection('ielts_private_exams'), transaction))
        existing.update(_stream_documents(database.collection('ielts_private_packages'), transaction))
        clean_ws, clean_quizzes = _sanitize_live_snapshot(initial_workspace, quizzes)
        payload = {'workspace': clean_ws, 'users': users, 'quizzes': clean_quizzes}
        refresh = build_refresh_plan(payload, existing)

        operations = []
        for path, value in refresh['writes'].items():
            parts = path.split('/')
            if len(parts) == 2 and parts[0] == 'ielts_students':
                old = existing.get(path)
                if old is None:
                    operations.append(('set', path, value))
                elif value.get('revoked') is True:
                    operations.append(('update', path, {'schemaVersion': 0, 'revoked': True}))
                else:
                    old_profile, new_profile = old.get('profile'), value.get('profile')
                    if (old.get('schemaVersion') != 1 or old.get('ownerUid') != parts[1]
                            or not isinstance(old_profile, dict) or not isinstance(new_profile, dict)
                            or old_profile.get('id') != new_profile.get('id')):
                        raise ProjectionRefreshError('Existing student root is not safe to refresh')
                    content = {key: value[key] for key in CONTENT_FIELDS if key in value and old.get(key) != value[key]}
                    if 'history' in value and value['history'] != old.get('history', []):
                        content['history'] = value['history']
                    merged_results = _merge_teacher_result_updates(old.get('results', []), value.get('results', []))
                    if merged_results != old.get('results', []):
                        content['results'] = merged_results
                    merged_profile = {**old_profile, **{key: new_profile[key] for key in TEACHER_PROFILE_FIELDS
                                                        if key in new_profile}}
                    # Propagate teacher-revoked permanents without overwriting student-earned items or balance.
                    new_revoked = ((new_profile.get('inventory') or {}).get('revokedPermanents') or [])
                    if isinstance(new_revoked, list) and new_revoked:
                        inv = dict(merged_profile.get('inventory') or {})
                        old_revoked = list(inv.get('revokedPermanents') or [])
                        revoked_set = set(str(x).strip() for x in [*old_revoked, *new_revoked] if str(x).strip())
                        if revoked_set != set(old_revoked):
                            inv['revokedPermanents'] = sorted(revoked_set)
                            inv['permanents'] = [p for p in (inv.get('permanents') or []) if str(p).strip() not in revoked_set]
                            for slot in ('equippedTitle', 'equippedTheme', 'equippedFrame', 'equippedPet'):
                                cur_eq = str(inv.get(slot) or '').strip()
                                if cur_eq and any(r == cur_eq or r.removeprefix('Danh hiệu: ').strip() == cur_eq for r in revoked_set):
                                    inv.pop(slot, None)
                            merged_profile['inventory'] = inv
                    if merged_profile != old_profile:
                        content['profile'] = merged_profile
                    if content:
                        operations.append(('update', path, content))
            elif write_exam_copies and len(parts) == 4 and parts[0] == 'ielts_students' and parts[2] == 'exam_content':
                operations.append(('set', path, value))
            elif len(parts) == 2 and (parts[0] == 'ielts_private_packages' or (write_exam_copies and parts[0] == 'ielts_private_exams')):
                operations.append(('set', path, value))
        if len(operations) > min(max_writes, 400):
            raise ProjectionRefreshError('Refresh exceeds atomic write limit')
        if len(json.dumps(operations, ensure_ascii=False).encode()) > 8_000_000:
            raise ProjectionRefreshError('Refresh exceeds atomic request size')
        # Recheck Auth immediately before commit. Auth and Firestore do not share a
        # transaction; operators must freeze Auth mapping for a rollout window.
        if _auth_mapping(auth_client, students) != users:
            raise ProjectionRefreshError('Auth mapping changed during refresh')
        for kind, path, value in operations:
            ref = database.document(path)
            if kind == 'set': transaction.set(ref, value)
            else: transaction.update(ref, value)
        if operations:
            if hasattr(transaction, '_commit') and getattr(transaction, '_id', None):
                transaction._commit()
            else:
                transaction.commit()
        elif hasattr(transaction, '_rollback') and getattr(transaction, '_id', None):
            transaction._rollback()
    except Exception:
        if hasattr(transaction, '_rollback') and getattr(transaction, '_id', None):
            try:
                transaction._rollback()
            except Exception:
                pass
        raise
    return {'sourceSha256': refresh['sourceSha256'], 'refreshSha256': refresh['refreshSha256'],
            'writes': len(operations), 'staleExamContentIds': refresh['staleExamContentIds'],
            'staleStudentIds': refresh['staleStudentIds']}
