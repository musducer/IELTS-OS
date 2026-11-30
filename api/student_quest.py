"""Server-owned package eligibility and own Live Arena presence.

Quest completion remains closed until attempt starts carry trusted Quest
context and the server can reproduce node question selection and rewards.
"""
from copy import deepcopy
import hashlib
import hmac
import json
import secrets
import time

try:
    from api.student_commands import StudentCommandError as QuestCommandError
    from api.student_commands import _entitled_exam, _identifier, _identity, _read, _root, _scheduled_ms
except ImportError:  # Vercel may import api modules from its function directory.
    from student_commands import StudentCommandError as QuestCommandError
    from student_commands import _entitled_exam, _identifier, _identity, _read, _root, _scheduled_ms


def _fingerprint(action, values):
    return hashlib.sha256(json.dumps({'action': action, 'values': values},
        sort_keys=True, separators=(',', ':')).encode()).hexdigest()


def _receipt(database, uid, request_id):
    return database.document(f'ielts_students/{uid}/questReceipts/{request_id}')


def _replay(receipt, uid, fingerprint):
    if receipt.get('ownerUid') != uid or receipt.get('fingerprint') != fingerprint:
        raise QuestCommandError(409, 'Request ID is already in use')
    return deepcopy(receipt['response'])


def _own_sessions(root, student_id):
    sessions = root.get('liveSessions', [])
    if (not isinstance(sessions, list) or any(not isinstance(row, dict) or
            str(row.get('studentId')) != student_id for row in sessions)):
        raise QuestCommandError(409, 'Live session ownership is invalid')
    return sessions


def start_package_attempt(database, verified_uid, payload, run_transaction):
    uid = _identity(verified_uid)
    package_id = _identifier(payload, 'packageId')
    attempt_id = _identifier(payload, 'packageAttemptId')
    fingerprint = _fingerprint('package_start', {'packageId': package_id})

    def command(transaction):
        root_ref, root = _root(database, uid, transaction)
        receipt_ref = _receipt(database, uid, attempt_id)
        existing = _read(receipt_ref, transaction)
        if existing is not None:
            return _replay(existing, uid, fingerprint)
        visible = root.get('realExamPackages')
        matches = [item for item in visible if isinstance(item, dict) and item.get('id') == package_id] if isinstance(visible, list) else []
        if len(matches) != 1 or matches[0].get('active') is not True:
            raise QuestCommandError(403, 'Package is unavailable')
        # The current migration projection omits passcodes and audience IDs.
        # A separate server-only policy document is required to start safely.
        private = _read(database.document(f'ielts_private_packages/{package_id}'), transaction)
        if (not isinstance(private, dict) or private.get('id') != package_id or
                private.get('active') is not True or
                private.get('audience') not in ('ALL', 'SPECIFIC') or
                not isinstance(private.get('quizIds'), list) or
                private['quizIds'] != matches[0].get('quizIds')):
            raise QuestCommandError(409, 'Package policy is not ready')
        student_id = root['profile']['id']
        if private['audience'] == 'SPECIFIC' and student_id not in (private.get('targetStudentIds') or []):
            raise QuestCommandError(403, 'Package is unavailable')
        now = int(time.time() * 1000)
        if private.get('scheduledStart') and now < _scheduled_ms(private['scheduledStart']):
            raise QuestCommandError(403, 'Package has not opened')
        if private.get('scheduledEnd') and now > _scheduled_ms(private['scheduledEnd']):
            raise QuestCommandError(403, 'Package is closed')
        passcode = private.get('passcode')
        if passcode and (not isinstance(payload.get('passcode'), str) or
                not hmac.compare_digest(payload['passcode'], str(passcode))):
            raise QuestCommandError(403, 'Package is unavailable')
        if not private['quizIds'] or len(set(private['quizIds'])) != len(private['quizIds']):
            raise QuestCommandError(409, 'Package policy is invalid')
        for exam_id in private['quizIds']:
            if not isinstance(exam_id, str) or not exam_id or '/' in exam_id:
                raise QuestCommandError(409, 'Package policy is invalid')
            _entitled_exam(database, uid, exam_id, transaction, student_id=student_id)
        counts = deepcopy(root.get('packageAttemptCounts'))
        if not isinstance(counts, dict):
            raise QuestCommandError(409, 'Package attempt migration is not ready')
        previous = counts.get(package_id)
        limit = private.get('maxAttempts')
        if type(previous) is not int or previous < 0 or type(limit) is not int or limit < 1:
            raise QuestCommandError(409, 'Package attempt policy is invalid')
        if previous >= limit:
            raise QuestCommandError(403, 'Package attempt limit reached')
        counts[package_id] = previous + 1
        response = {'packageId': package_id, 'packageAttemptId': attempt_id,
                    'testTakerId': str(100000 + secrets.randbelow(900000)),
                    'quizIds': deepcopy(private['quizIds']), 'startedAt': now}
        transaction.update(root_ref, {'packageAttemptCounts': counts})
        transaction.set(receipt_ref, {'ownerUid': uid, 'fingerprint': fingerprint,
                                      'response': deepcopy(response), 'createdAt': now})
        return response

    return run_transaction(database, command)


def arena_heartbeat(database, verified_uid, payload, run_transaction):
    uid = _identity(verified_uid)
    request_id = _identifier(payload, 'requestId')
    attempt_id = _identifier(payload, 'attemptId')
    fingerprint = _fingerprint('arena_heartbeat', {'attemptId': attempt_id})

    def command(transaction):
        root_ref, root = _root(database, uid, transaction)
        receipt_ref = _receipt(database, uid, request_id)
        existing = _read(receipt_ref, transaction)
        if existing is not None:
            return _replay(existing, uid, fingerprint)
        attempt = _read(database.document(f'ielts_students/{uid}/attempts/{attempt_id}'), transaction)
        if (not isinstance(attempt, dict) or attempt.get('ownerUid') != uid or
                attempt.get('attemptId') != attempt_id or attempt.get('status') != 'in_progress'):
            raise QuestCommandError(403, 'Active attempt is unavailable')
        exam = _entitled_exam(database, uid, attempt['examId'], transaction,
                              student_id=root['profile']['id'])
        questions = [q for q in exam['questions'] if isinstance(q, dict) and q.get('type') != 'WRITING']
        total = len(questions)
        if total < 1 or total > 200:
            raise QuestCommandError(409, 'Live exam state is invalid')
        answers = attempt.get('answers')
        if not isinstance(answers, dict):
            raise QuestCommandError(409, 'Attempt answers are invalid')
        answered = sum(1 for q in questions if answers.get(str(q.get('id'))) not in (None, '', []))
        student_id = root['profile']['id']
        sessions = _own_sessions(root, student_id)
        prior_cheat = any(row.get('isCheating') is True for row in sessions)
        now = int(time.time() * 1000)
        session = {'id': student_id, 'studentId': student_id,
                   'studentName': str(root['profile'].get('name') or ''),
                   'quizId': attempt['examId'], 'quizTitle': str(exam.get('title') or ''),
                   'answeredCount': answered, 'totalQ': total, 'lastUpdate': now,
                   'isCheating': prior_cheat, 'progressPct': round(100 * answered / total, 2)}
        response = deepcopy(session)
        transaction.update(root_ref, {'liveSessions': [session]})
        transaction.set(receipt_ref, {'ownerUid': uid, 'fingerprint': fingerprint,
                                      'response': response, 'createdAt': now})
        return response

    return run_transaction(database, command)


def arena_stop(database, verified_uid, payload, run_transaction):
    uid = _identity(verified_uid)
    request_id = _identifier(payload, 'requestId')
    fingerprint = _fingerprint('arena_stop', {})

    def command(transaction):
        root_ref, root = _root(database, uid, transaction)
        receipt_ref = _receipt(database, uid, request_id)
        existing = _read(receipt_ref, transaction)
        if existing is not None:
            return _replay(existing, uid, fingerprint)
        _own_sessions(root, root['profile']['id'])
        response = {'stopped': True}
        transaction.update(root_ref, {'liveSessions': []})
        transaction.set(receipt_ref, {'ownerUid': uid, 'fingerprint': fingerprint,
                                      'response': response, 'createdAt': int(time.time() * 1000)})
        return response

    return run_transaction(database, command)


def _current_assignment(database, root, assignment_id, transaction):
    visible = root.get('topicAssignments')
    if (not isinstance(visible, list) or
            sum(isinstance(item, dict) and item.get('id') == assignment_id for item in visible) != 1):
        raise QuestCommandError(403, 'Quest is unavailable')
    workspace = _read(database.document('ielts_workspace/trung_linh_data'), transaction)
    assignments = workspace.get('topicAssignments') if isinstance(workspace, dict) else None
    matches = [item for item in assignments if isinstance(item, dict) and item.get('id') == assignment_id] if isinstance(assignments, list) else []
    if len(matches) != 1:
        raise QuestCommandError(409, 'Quest policy is not ready')
    assignment = matches[0]
    student_id = root['profile']['id']
    if assignment.get('audience', 'ALL') not in ('ALL', 'SPECIFIC'):
        raise QuestCommandError(409, 'Quest audience is invalid')
    if assignment.get('audience') == 'SPECIFIC' and student_id not in (assignment.get('targetStudentIds') or []):
        raise QuestCommandError(403, 'Quest is unavailable')
    return assignment


def _progress(root, assignment_id):
    rows = root.get('questProgress')
    if not isinstance(rows, list):
        raise QuestCommandError(409, 'Quest progress migration is not ready')
    student_id = root['profile']['id']
    if any(not isinstance(row, dict) or row.get('studentId') != student_id for row in rows):
        raise QuestCommandError(409, 'Quest progress ownership is invalid')
    matches = [row for row in rows if row.get('topicAssignmentId') == assignment_id]
    if len(matches) > 1 or matches and matches[0].get('serverVersion') != 1:
        raise QuestCommandError(409, 'Legacy Quest progress needs verification')
    return rows, deepcopy(matches[0]) if matches else {'serverVersion': 1, 'studentId': student_id,
        'topicAssignmentId': assignment_id, 'attempts': {}, 'completedNodeIds': [],
        'unlockedRewards': []}


def _check_open(assignment, node, now):
    starts = [value for value in (assignment.get('openDate'), node.get('openDate')) if value]
    ends = [value for value in (assignment.get('closeDate'), node.get('closeDate')) if value]
    if any(now < _scheduled_ms(value) for value in starts):
        raise QuestCommandError(403, 'Quest node has not opened')
    if any(now > _scheduled_ms(value) for value in ends):
        raise QuestCommandError(403, 'Quest node is closed')


def start_quest_node(database, verified_uid, payload, run_transaction):
    uid = _identity(verified_uid)
    assignment_id = _identifier(payload, 'assignmentId')
    node_id = _identifier(payload, 'nodeId')
    attempt_id = _identifier(payload, 'attemptId')

    def command(transaction):
        root_ref, root = _root(database, uid, transaction)
        attempt_ref = database.document(f'ielts_students/{uid}/attempts/{attempt_id}')
        existing = _read(attempt_ref, transaction)
        if existing is not None:
            if (existing.get('ownerUid') != uid or existing.get('questAssignmentId') != assignment_id or
                    existing.get('questNodeId') != node_id or not isinstance(existing.get('startReceipt'), dict)):
                raise QuestCommandError(409, 'Attempt ID is already in use')
            return deepcopy(existing['startReceipt'])
        assignment = _current_assignment(database, root, assignment_id, transaction)
        nodes = assignment.get('nodes')
        if not isinstance(nodes, list):
            raise QuestCommandError(409, 'Quest policy is invalid')
        matches = [(i, node) for i, node in enumerate(nodes) if isinstance(node, dict) and node.get('id') == node_id]
        if len(matches) != 1:
            raise QuestCommandError(403, 'Quest node is unavailable')
        node_index, node = matches[0]
        rows, progress = _progress(root, assignment_id)
        attempts = progress.get('attempts')
        if not isinstance(attempts, dict):
            raise QuestCommandError(409, 'Quest progress is invalid')
        if any(item.get('passed') is True for item in attempts.get(node_id, []) if isinstance(item, dict)):
            raise QuestCommandError(403, 'Quest node is already complete')
        if node_index > 0:
            prior = nodes[node_index - 1]
            if not any(item.get('passed') is True for item in attempts.get(prior['id'], []) if isinstance(item, dict)):
                raise QuestCommandError(403, 'Previous Quest node is incomplete')
        now = int(time.time() * 1000)
        _check_open(assignment, node, now)
        exam_id = node.get('testId')
        if not isinstance(exam_id, str) or not exam_id or '/' in exam_id:
            raise QuestCommandError(409, 'Quest exam is invalid')
        exam = _entitled_exam(database, uid, exam_id, transaction,
                              student_id=root['profile']['id'])
        questions = exam['questions']
        count = node.get('questionCount')
        if type(count) is not int or count < 1 or count > len(questions):
            raise QuestCommandError(409, 'Quest question policy is invalid')
        selected = questions[:count]
        supported = {'CHOICE', 'CHOICE_MULTIPLE', 'MATCHING', 'DRAG_DROP', 'MAP_DRAG',
                     'FLOW_DRAG', 'DRAG_DROP_HEADING', 'BLANK', 'SHORT_ANSWER',
                     'TRUE_FALSE', 'DIAGRAM_LABEL'}
        ids = [str(question.get('id') or '') for question in selected if isinstance(question, dict)]
        if (len(ids) != count or len(set(ids)) != count or not all(ids) or
                any(question.get('type') not in supported for question in selected)):
            raise QuestCommandError(409, 'Quest scoring is unavailable')
        receipt = {'attemptId': attempt_id, 'examId': exam_id, 'assignmentId': assignment_id,
                   'nodeId': node_id, 'questionIds': ids, 'revision': 0,
                   'status': 'in_progress', 'startedAt': now}
        transaction.set(attempt_ref, {'attemptId': attempt_id, 'examId': exam_id,
            'ownerUid': uid, 'revision': 0, 'status': 'in_progress', 'answers': {},
            'startedAt': now, 'questAssignmentId': assignment_id,
            'questNodeId': node_id, 'questQuestionIds': ids,
            'startReceipt': deepcopy(receipt)})
        return receipt

    return run_transaction(database, command)


def complete_quest_node(database, verified_uid, payload, run_transaction):
    uid = _identity(verified_uid)
    attempt_id = _identifier(payload, 'attemptId')
    request_id = _identifier(payload, 'requestId')
    fingerprint = _fingerprint('quest_complete', {'attemptId': attempt_id})

    def command(transaction):
        root_ref, root = _root(database, uid, transaction)
        receipt_ref = _receipt(database, uid, request_id)
        existing = _read(receipt_ref, transaction)
        if existing is not None:
            return _replay(existing, uid, fingerprint)
        attempt = _read(database.document(f'ielts_students/{uid}/attempts/{attempt_id}'), transaction)
        if (not isinstance(attempt, dict) or attempt.get('ownerUid') != uid or
                attempt.get('status') != 'submitted' or
                not isinstance(attempt.get('questQuestionIds'), list) or
                not isinstance(attempt.get('submitReceipt'), dict)):
            raise QuestCommandError(409, 'Quest attempt is not ready')
        assignment_id = attempt.get('questAssignmentId')
        node_id = attempt.get('questNodeId')
        if not isinstance(assignment_id, str) or not isinstance(node_id, str):
            raise QuestCommandError(409, 'Quest launch context is missing')
        assignment = _current_assignment(database, root, assignment_id, transaction)
        nodes = assignment.get('nodes')
        matches = [(i, node) for i, node in enumerate(nodes) if isinstance(node, dict) and node.get('id') == node_id] if isinstance(nodes, list) else []
        if len(matches) != 1 or matches[0][1].get('testId') != attempt.get('examId'):
            raise QuestCommandError(409, 'Quest policy changed')
        node_index, node = matches[0]
        if node.get('questionCount') != len(attempt['questQuestionIds']):
            raise QuestCommandError(409, 'Quest question policy changed')
        if assignment.get('rewards') not in (None, []):
            raise QuestCommandError(409, 'Quest rewards require server validation')
        rows, progress = _progress(root, assignment_id)
        attempts = deepcopy(progress.get('attempts'))
        if not isinstance(attempts, dict):
            raise QuestCommandError(409, 'Quest progress is invalid')
        if any(item.get('resultId') == attempt_id for items in attempts.values() if isinstance(items, list)
               for item in items if isinstance(item, dict)):
            raise QuestCommandError(409, 'Quest attempt is already recorded')
        receipt = attempt['submitReceipt']
        score, total = receipt.get('score'), receipt.get('total')
        if type(score) is not int or type(total) is not int or total < 1 or not 0 <= score <= total:
            raise QuestCommandError(409, 'Quest score is invalid')
        threshold = node.get('passingThresholdPercent')
        if type(threshold) not in (int, float) or not 0 <= threshold <= 100:
            raise QuestCommandError(409, 'Quest threshold is invalid')
        percentage = round(100 * score / total, 2)
        passed = percentage >= threshold
        now = int(time.time() * 1000)
        node_attempts = attempts.get(node_id, [])
        if not isinstance(node_attempts, list):
            raise QuestCommandError(409, 'Quest progress is invalid')
        node_attempts.append({'id': attempt_id, 'resultId': attempt_id, 'score': score,
            'totalQuestions': total, 'percentage': percentage, 'passed': passed,
            'submittedAt': receipt.get('submittedAt', now), 'attemptCount': len(node_attempts) + 1})
        attempts[node_id] = node_attempts
        completed = [item['id'] for item in nodes if any(a.get('passed') is True for a in attempts.get(item['id'], [])
                     if isinstance(a, dict))]
        progress.update({'attempts': attempts, 'completedNodeIds': completed,
                         'currentNodeIndex': next((i for i, item in enumerate(nodes) if item['id'] not in completed), len(nodes)),
                         'totalAccumulatedScore': sum(max((a.get('score', 0) for a in attempts.get(item['id'], [])
                             if isinstance(a, dict)), default=0) for item in nodes),
                         'updatedAt': now})
        streak = 0
        for item in nodes:
            first = attempts.get(item['id'], [])
            if not first or first[0].get('passed') is not True:
                break
            streak += 1
        progress['currentStreak'] = streak
        updated_rows = [item for item in rows if item.get('topicAssignmentId') != assignment_id] + [progress]
        response = {'attemptId': attempt_id, 'assignmentId': assignment_id, 'nodeId': node_id,
                    'score': score, 'total': total, 'percentage': percentage, 'passed': passed,
                    'currentNodeIndex': progress['currentNodeIndex']}
        transaction.update(root_ref, {'questProgress': updated_rows})
        transaction.set(receipt_ref, {'ownerUid': uid, 'fingerprint': fingerprint,
                                      'response': deepcopy(response), 'createdAt': now})
        return response

    return run_transaction(database, command)
