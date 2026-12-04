"""Server-owned package eligibility, Quest lifecycle/rewards, and own Live Arena presence.

All mutations validate ownership against the verified Auth UID and commit inside
one Firestore transaction with an idempotent receipt.
"""
from copy import deepcopy
import hashlib
import hmac
import json
import re
import secrets
import time

try:
    from api.question_counting import answered_scoring_unit_count, scoring_unit_count
except ImportError:
    from question_counting import answered_scoring_unit_count, scoring_unit_count

try:
    from api.student_commands import StudentCommandError as QuestCommandError
    from api.student_commands import _entitled_exam, _identifier, _identity, _is_writing_exam, _read, _root, _scheduled_ms
except ImportError:  # Vercel may import api modules from its function directory.
    from student_commands import StudentCommandError as QuestCommandError
    from student_commands import _entitled_exam, _identifier, _identity, _is_writing_exam, _read, _root, _scheduled_ms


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
            _entitled_exam(database, uid, exam_id, transaction, student_id=student_id, allow_container_inactive=True)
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
    client_cheating = payload.get('isCheating') is True
    fingerprint = _fingerprint('arena_heartbeat', {'attemptId': attempt_id, 'isCheating': client_cheating})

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
                              student_id=root['profile']['id'],
                              allow_container_inactive=bool(attempt.get('questAssignmentId') or attempt.get('realExamPackageId')))
        answers = attempt.get('answers')
        if not isinstance(answers, dict):
            raise QuestCommandError(409, 'Attempt answers are invalid')
        if _is_writing_exam(exam):
            tasks = exam.get('writingTasks') if isinstance(exam.get('writingTasks'), list) and exam.get('writingTasks') else [{'id': 'writing_task_1'}, {'id': 'writing_task_2'}]
            total = max(1, len(tasks))
            answered = sum(1 for t in tasks if isinstance(t, dict) and str(answers.get(str(t.get('id') or '')) or '').strip())
        else:
            questions = [q for q in exam['questions'] if isinstance(q, dict) and str(q.get('type') or '').upper() != 'WRITING']
            sections = exam.get('sections')
            grouped = [[q for q in section.get('questions', []) if isinstance(q, dict) and str(q.get('type') or '').upper() != 'WRITING']
                       for section in sections if isinstance(section, dict) and isinstance(section.get('questions'), list)] if isinstance(sections, list) else []
            if grouped and [q.get('id') for group in grouped for q in group] == [q.get('id') for q in questions]:
                total = sum(scoring_unit_count(group) for group in grouped)
                answered = sum(answered_scoring_unit_count(group, answers) for group in grouped)
            else:
                total = scoring_unit_count(questions)
                answered = answered_scoring_unit_count(questions, answers)
            if total < 1 or total > 200:
                raise QuestCommandError(409, 'Live exam state is invalid')
        student_id = root['profile']['id']
        student_email = str(root['profile'].get('email') or '').strip().lower()
        sessions = _own_sessions(root, student_id)
        prior_cheat = any(row.get('isCheating') is True for row in sessions) or client_cheating
        # Read teacher Live Arena document before transaction writes so teacher sees real-time progress.
        live_ref = database.document('ielts_workspace/live_arena')
        live_doc = _read(live_ref, transaction)
        now = int(time.time() * 1000)
        session = {'id': student_email or student_id, 'studentId': student_id,
                   'studentName': str(root['profile'].get('name') or ''),
                   'quizId': attempt['examId'], 'quizTitle': str(exam.get('title') or ''),
                   'answeredCount': answered, 'totalQ': total, 'lastUpdate': now,
                   'isCheating': prior_cheat, 'progressPct': round(100 * answered / total, 2)}
        response = deepcopy(session)
        transaction.update(root_ref, {'liveSessions': [session]})
        transaction.set(receipt_ref, {'ownerUid': uid, 'fingerprint': fingerprint,
                                      'response': response, 'createdAt': now})
        if isinstance(live_doc, dict):
            existing_live = live_doc.get('sessions') if isinstance(live_doc.get('sessions'), list) else []
            filtered = [row for row in existing_live if isinstance(row, dict)
                        and str(row.get('studentId') or '') != student_id
                        and (not student_email or str(row.get('id') or '').strip().lower() != student_email)]
            filtered.append(session)
            transaction.update(live_ref, {'sessions': filtered})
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
        student_id = root['profile']['id']
        student_email = str(root['profile'].get('email') or '').strip().lower()
        _own_sessions(root, student_id)
        live_ref = database.document('ielts_workspace/live_arena')
        live_doc = _read(live_ref, transaction)
        response = {'stopped': True}
        transaction.update(root_ref, {'liveSessions': []})
        transaction.set(receipt_ref, {'ownerUid': uid, 'fingerprint': fingerprint,
                                      'response': response, 'createdAt': int(time.time() * 1000)})
        if isinstance(live_doc, dict) and isinstance(live_doc.get('sessions'), list):
            filtered = [row for row in live_doc['sessions'] if isinstance(row, dict)
                        and str(row.get('studentId') or '') != student_id
                        and (not student_email or str(row.get('id') or '').strip().lower() != student_email)]
            transaction.update(live_ref, {'sessions': filtered})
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
    if len(matches) > 1:
        raise QuestCommandError(409, 'Legacy Quest progress needs verification')
    if matches:
        existing = deepcopy(matches[0])
        # Validate migrated legacy progress shape before upgrading to serverVersion=1.
        if existing.get('serverVersion') not in (None, 1):
            raise QuestCommandError(409, 'Legacy Quest progress needs verification')
        if (not isinstance(existing.get('attempts', {}), dict) or
                not isinstance(existing.get('completedNodeIds', []), list) or
                not isinstance(existing.get('unlockedRewards', []), list)):
            raise QuestCommandError(409, 'Quest progress is invalid')
        existing.setdefault('attempts', {})
        existing.setdefault('completedNodeIds', [])
        existing.setdefault('unlockedRewards', [])
        existing['serverVersion'] = 1
        return rows, existing
    return rows, {'serverVersion': 1, 'studentId': student_id,
        'topicAssignmentId': assignment_id, 'attempts': {}, 'completedNodeIds': [],
        'unlockedRewards': []}


def _check_open(assignment, node, now):
    starts = [value for value in (assignment.get('openDate'), node.get('openDate')) if value]
    ends = [value for value in (assignment.get('closeDate'), node.get('closeDate')) if value]
    if any(now < _scheduled_ms(value) for value in starts):
        raise QuestCommandError(403, 'Quest node has not opened')
    if any(now > _scheduled_ms(value) for value in ends):
        raise QuestCommandError(403, 'Quest node is closed')


def _parse_quest_coin_reward(value):
    cleaned = re.sub(r'[,\s]', '', str(value or ''))
    match = re.search(r'-?\d+(?:\.\d+)?', cleaned)
    if not match:
        return 0
    try:
        parsed = int(float(match.group(0)))
    except ValueError:
        return 0
    return max(0, parsed)


def _evaluate_quest_rewards(assignment, progress):
    nodes = assignment.get('nodes') or []
    node_ids = {str(n.get('id')) for n in nodes if isinstance(n, dict) and n.get('id')}
    completed_count = sum(1 for nid in (progress.get('completedNodeIds') or []) if str(nid) in node_ids)
    total_score = int(progress.get('totalAccumulatedScore') or 0)
    streak = int(progress.get('currentStreak') or 0)
    matched = []
    for reward in (assignment.get('rewards') or []):
        if not isinstance(reward, dict) or not reward.get('id'):
            continue
        try:
            target = max(0.0, float(reward.get('targetValue') or 0))
        except (TypeError, ValueError):
            continue
        trigger = str(reward.get('type') or '')
        if trigger == 'milestone' and completed_count >= target:
            matched.append(reward)
        elif trigger == 'total_score' and total_score >= target:
            matched.append(reward)
        elif trigger == 'streak' and streak >= target:
            matched.append(reward)
    return matched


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
                              student_id=root['profile']['id'], allow_container_inactive=True)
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
                any(str(question.get('type') or '').upper() not in supported for question in selected)):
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

        # Server-authoritative Quest reward evaluation & grant (matching src/quest.ts)
        already_unlocked = set(str(r) for r in (progress.get('unlockedRewards') or []))
        newly_unlocked = [r for r in _evaluate_quest_rewards(assignment, progress) if str(r['id']) not in already_unlocked]
        awarded_coins = 0
        granted_permanents = []
        granted_consumables = {}
        profile = deepcopy(root['profile'])
        catalog = root.get('giftCatalog') if isinstance(root.get('giftCatalog'), list) else []
        enabled_permanents = {str(item.get('name') or '').strip() for item in catalog
                              if isinstance(item, dict) and item.get('enabled') is True and item.get('kind') == 'permanent'}
        enabled_consumables = {str(item.get('name') or '').strip() for item in catalog
                               if isinstance(item, dict) and item.get('enabled') is True and item.get('kind') == 'consumable'}
        profile_mutated = False
        if newly_unlocked:
            inventory = deepcopy(profile.get('inventory') or {})
            if not isinstance(inventory, dict):
                inventory = {}
            consumables = deepcopy(inventory.get('consumables') or {})
            permanents = list(inventory.get('permanents') or [])
            revoked = set(inventory.get('revokedPermanents') or [])
            for reward in newly_unlocked:
                rtype = str(reward.get('rewardType') or '')
                rval = str(reward.get('rewardValue') or '').strip()
                if rtype == 'coins':
                    coins_delta = _parse_quest_coin_reward(rval)
                    if coins_delta > 0:
                        awarded_coins += coins_delta
                elif rtype == 'permanent_gift' and rval in enabled_permanents and rval not in revoked:
                    if rval not in permanents:
                        permanents.append(rval)
                        granted_permanents.append(rval)
                elif rtype == 'consumable_gift' and rval in enabled_consumables:
                    qty = max(1, int(reward.get('rewardQuantity') or 1)) if str(reward.get('rewardQuantity') or '1').isdigit() else 1
                    consumables[rval] = int(consumables.get(rval) or 0) + qty
                    granted_consumables[rval] = granted_consumables.get(rval, 0) + qty
            if awarded_coins > 0 or granted_permanents or granted_consumables:
                cur_coins = profile.get('coins', 0)
                if type(cur_coins) is not int or cur_coins < 0:
                    cur_coins = 0
                profile['coins'] = cur_coins + awarded_coins
                inventory['consumables'] = consumables
                inventory['permanents'] = permanents
                profile['inventory'] = inventory
                profile_mutated = True
            progress['unlockedRewards'] = list(progress.get('unlockedRewards') or []) + [str(r['id']) for r in newly_unlocked]

        updated_rows = [item for item in rows if item.get('topicAssignmentId') != assignment_id] + [progress]
        # Annotate the submitted result with questPassed so Review gating stays server-authoritative.
        updated_results = deepcopy(root.get('results') or [])
        results_mutated = False
        for item in updated_results:
            if isinstance(item, dict) and str(item.get('id') or '') == attempt_id:
                item['questPassed'] = passed
                results_mutated = True

        response = {'attemptId': attempt_id, 'assignmentId': assignment_id, 'nodeId': node_id,
                    'score': score, 'total': total, 'percentage': percentage, 'passed': passed,
                    'currentNodeIndex': progress['currentNodeIndex'],
                    'unlockedRewardIds': [str(r['id']) for r in newly_unlocked],
                    'awardedCoins': awarded_coins,
                    'grantedPermanents': granted_permanents,
                    'grantedConsumables': granted_consumables,
                    'questProgress': deepcopy(progress)}
        if profile_mutated:
            response['coins'] = profile['coins']
        # Read workspace before transaction writes to mirror Quest progress, questPassed & rewards for teacher UI.
        ws_ref = database.document('ielts_workspace/trung_linh_data')
        ws = _read(ws_ref, transaction)
        root_update = {'questProgress': updated_rows}
        if profile_mutated:
            root_update['profile'] = profile
        if results_mutated:
            root_update['results'] = updated_results
        transaction.update(root_ref, root_update)
        transaction.set(receipt_ref, {'ownerUid': uid, 'fingerprint': fingerprint,
                                      'response': deepcopy(response), 'createdAt': now})
        if isinstance(ws, dict):
            ws_update = {}
            sid = root['profile']['id']
            ws_qp = ws.get('questProgress')
            if isinstance(ws_qp, list):
                ws_update['questProgress'] = [
                    item for item in ws_qp
                    if not (isinstance(item, dict) and str(item.get('studentId') or '') == sid and str(item.get('topicAssignmentId') or '') == assignment_id)
                ] + [deepcopy(progress)]
            if isinstance(ws.get('quizResults'), list):
                ws_update['quizResults'] = [
                    {**r, 'questPassed': passed} if isinstance(r, dict) and str(r.get('id') or '') == attempt_id else r
                    for r in ws['quizResults']
                ]
            if profile_mutated and isinstance(ws.get('students'), list):
                ws_update['students'] = [
                    {**s, 'coins': profile['coins'], 'inventory': deepcopy(profile['inventory'])}
                    if isinstance(s, dict) and str(s.get('id') or '') == sid else s
                    for s in ws['students']
                ]
            if ws_update:
                transaction.update(ws_ref, ws_update)
        return response

    return run_transaction(database, command)
