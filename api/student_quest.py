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


def complete_quest_node(database, verified_uid, payload, run_transaction):
    _identity(verified_uid)
    raise QuestCommandError(409, 'Quest progression requires server-verified launch context')
