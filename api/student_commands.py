"""Trusted student attempt commands. The caller must supply a verified Auth UID.

Firestore writes are made only inside the caller's Admin SDK transactional wrapper.
No command accepts a client score, reward, balance, or answer key as authority.
"""
from copy import deepcopy
from datetime import datetime, timezone, timedelta
import hashlib
import html
import hmac
import json
import re
import time


class StudentCommandError(Exception):
    def __init__(self, status_code, detail):
        self.status_code = status_code
        self.detail = detail
        super().__init__(detail)


def _invalid(detail="Invalid student command"):
    raise StudentCommandError(422, detail)


def _identity(uid):
    if not isinstance(uid, str) or not uid or '/' in uid or len(uid) > 128:
        raise StudentCommandError(401, "Invalid authenticated identity")
    return uid


def _identifier(payload, key):
    if not isinstance(payload, dict):
        _invalid()
    value = payload.get(key)
    if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", value):
        _invalid(f"Invalid {key}")
    return value


def _revision(payload):
    value = payload.get('revision')
    if type(value) is not int or value < 0:
        _invalid("Invalid revision")
    return value


def _answers(payload, required=True):
    if 'answers' not in payload and not required:
        return None
    value = payload.get('answers')
    if not isinstance(value, dict) or len(value) > 200:
        _invalid("Invalid answers")
    for key, answer in value.items():
        if not isinstance(key, str) or not re.fullmatch(r"[A-Za-z0-9_.:-]{1,128}", key):
            _invalid("Invalid answers")
        if not isinstance(answer, (str, int, float, bool, list)) or isinstance(answer, str) and len(answer) > 10000:
            _invalid("Invalid answers")
        if isinstance(answer, list) and (len(answer) > 30 or any(not isinstance(v, (str, int)) for v in answer)):
            _invalid("Invalid answers")
    if len(json.dumps(value, ensure_ascii=False)) > 200000:
        _invalid("Invalid answers")
    return deepcopy(value)


def _fingerprint(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False,
                                     separators=(',', ':')).encode('utf-8')).hexdigest()


def _read(ref, transaction=None):
    snapshot = ref.get(transaction=transaction) if transaction is not None else ref.get()
    return snapshot.to_dict() if snapshot.exists else None


def _root(database, uid, transaction):
    ref = database.document(f'ielts_students/{uid}')
    row = _read(ref, transaction)
    profile = row.get('profile') if isinstance(row, dict) else None
    if (not isinstance(row, dict) or row.get('schemaVersion') != 1 or
            row.get('ownerUid') != uid or not isinstance(profile, dict) or
            not isinstance(profile.get('id'), str) or not profile['id']):
        raise StudentCommandError(409, "Student data migration is not ready")
    return ref, row


def _scheduled_ms(value):
    if not isinstance(value, str):
        raise StudentCommandError(409, "Exam schedule is invalid")
    try:
        parsed = datetime.fromisoformat(value.replace('Z', '+00:00'))
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone(timedelta(hours=7)))
        return int(parsed.timestamp() * 1000)
    except ValueError as exc:
        raise StudentCommandError(409, "Exam schedule is invalid") from exc


def _entitled_exam(database, uid, exam_id, transaction, student_id=None, passcode=None, starting=False):
    # Live teacher content is the authority for publication, policy, and scoring.
    # A per-UID exam projection may lag a new publish or a withdrawal.
    private = _read(database.document(f'ielts_workspace/trung_linh_data/quizzes/{exam_id}'), transaction)
    if (not isinstance(private, dict) or private.get('id') != exam_id or
            private.get('active') is not True or not isinstance(private.get('questions'), list)):
        raise StudentCommandError(409, "Exam is not ready")
    audience = private.get('audience', 'ALL')
    if audience not in ('ALL', 'SPECIFIC'):
        raise StudentCommandError(409, "Exam audience is invalid")
    if audience == 'SPECIFIC':
        targets = private.get('targetStudentIds')
        if not isinstance(targets, list) or student_id not in targets:
            raise StudentCommandError(403, "Exam is unavailable")
    if starting:
        now = int(time.time() * 1000)
        if private.get('scheduledStart') and now < _scheduled_ms(private['scheduledStart']):
            raise StudentCommandError(403, "Exam has not opened")
        if private.get('scheduledEnd') and now > _scheduled_ms(private['scheduledEnd']):
            raise StudentCommandError(403, "Exam is closed")
        expected_passcode = private.get('passcode')
        if expected_passcode and (not isinstance(passcode, str) or
                                  not hmac.compare_digest(passcode, str(expected_passcode))):
            raise StudentCommandError(403, "Exam is unavailable")
    return private


def read_exam_content(database, verified_uid, payload):
    uid = _identity(verified_uid)
    exam_id = _identifier(payload, 'examId')
    _, root = _root(database, uid, None)
    exam = _entitled_exam(database, uid, exam_id, None,
                          student_id=root['profile']['id'], passcode=payload.get('passcode'),
                          starting=True)
    try:
        from api.student_read_model import public_exam
    except ImportError:
        from student_read_model import public_exam
    return public_exam(exam)


def _attempt_ref(database, uid, attempt_id):
    return database.document(f'ielts_students/{uid}/attempts/{attempt_id}')


def _owned_attempt(database, uid, attempt_id, transaction):
    ref = _attempt_ref(database, uid, attempt_id)
    row = _read(ref, transaction)
    if not isinstance(row, dict) or row.get('ownerUid') != uid or row.get('attemptId') != attempt_id:
        raise StudentCommandError(404, "Attempt not found")
    return ref, row


def start_attempt(database, verified_uid, payload, run_transaction):
    uid = _identity(verified_uid)
    exam_id = _identifier(payload, 'examId')
    attempt_id = _identifier(payload, 'attemptId')

    def command(transaction):
        root_ref, root = _root(database, uid, transaction)
        attempt_ref = _attempt_ref(database, uid, attempt_id)
        existing = _read(attempt_ref, transaction)
        if existing is not None:
            if existing.get('ownerUid') != uid or existing.get('examId') != exam_id:
                raise StudentCommandError(409, "Attempt ID is already in use")
            return deepcopy(existing['startReceipt'])
        exam = _entitled_exam(database, uid, exam_id, transaction,
                              student_id=root['profile']['id'], passcode=payload.get('passcode'),
                              starting=True)
        counts = deepcopy(root.get('attemptCounts') or {})
        if not isinstance(counts, dict):
            raise StudentCommandError(409, "Student attempt state is invalid")
        previous = counts.get(exam_id, 0)
        if type(previous) is not int or previous < 0:
            raise StudentCommandError(409, "Student attempt state is invalid")
        migrated_results = root.get('results', [])
        if not isinstance(migrated_results, list):
            raise StudentCommandError(409, "Student attempt state is invalid")
        previous = max(previous, sum(1 for item in migrated_results
                                     if isinstance(item, dict) and item.get('quizId') == exam_id))
        practice = (exam.get('deliveryMode') == 'practice' or
                    exam.get('practiceMode') is True or
                    (exam.get('deliveryMode') not in ('exam', 'practice') and
                     exam.get('audioMode') == 'practice' and
                     re.search(r'listen|integrated', str(exam.get('type') or ''), re.I)))
        policy = exam.get('examPolicy') if isinstance(exam.get('examPolicy'), dict) else {}
        limit = policy.get('maxAttempts', exam.get('maxAttempts', 1))
        if not practice and (type(limit) is not int or limit < 1):
            raise StudentCommandError(409, "Exam attempt policy is invalid")
        if not practice and previous >= limit:
            raise StudentCommandError(403, "Attempt limit reached")
        now = int(time.time() * 1000)
        receipt = {'attemptId': attempt_id, 'examId': exam_id, 'revision': 0,
                   'status': 'in_progress', 'startedAt': now}
        transaction.set(attempt_ref, {**receipt, 'ownerUid': uid, 'answers': {},
                                      'startReceipt': deepcopy(receipt)})
        counts[exam_id] = previous + 1
        transaction.update(root_ref, {'attemptCounts': counts})
        return receipt

    return run_transaction(database, command)


def autosave_attempt(database, verified_uid, payload, run_transaction):
    uid = _identity(verified_uid)
    attempt_id = _identifier(payload, 'attemptId')
    revision = _revision(payload)
    answers = _answers(payload)
    fingerprint = _fingerprint(answers)

    def command(transaction):
        _root(database, uid, transaction)
        attempt_ref, attempt = _owned_attempt(database, uid, attempt_id, transaction)
        if attempt.get('status') != 'in_progress':
            raise StudentCommandError(409, "Attempt is already submitted")
        if (attempt.get('revision') == revision + 1 and
                attempt.get('lastAutosaveFingerprint') == fingerprint and
                attempt.get('lastAutosaveRevision') == revision):
            return deepcopy(attempt['autosaveReceipt'])
        if attempt.get('revision') != revision:
            raise StudentCommandError(409, "Stale attempt revision")
        root = _read(database.document(f'ielts_students/{uid}'), transaction)
        _entitled_exam(database, uid, attempt['examId'], transaction,
                       student_id=root['profile']['id'])
        receipt = {'attemptId': attempt_id, 'revision': revision + 1,
                   'status': 'in_progress'}
        transaction.update(attempt_ref, {'answers': answers, 'revision': revision + 1,
                                         'lastAutosaveRevision': revision,
                                         'lastAutosaveFingerprint': fingerprint,
                                         'autosaveReceipt': deepcopy(receipt),
                                         'updatedAt': int(time.time() * 1000)})
        return receipt

    return run_transaction(database, command)


def _clean(value):
    text = html.unescape(re.sub(r'<[^>]*>', ' ', str(value if value is not None else '')))
    return re.sub(r'\s+', ' ', text).strip().casefold()


def _resolve_option(question, value):
    options = question.get('options') if isinstance(question.get('options'), list) else []
    raw = str(value if value is not None else '').strip()
    index = int(raw) if raw.isdigit() else ord(raw.upper()) - 65 if re.fullmatch(r'[A-Za-z]', raw) else -1
    if 0 <= index < len(options):
        raw = str(options[index])
    return re.sub(r'^[A-Ka-k](?:[.)]\s*|\s+)', '', raw).strip()


def _heading_parts(value):
    raw = html.unescape(re.sub(r'<[^>]*>', ' ', str(value if value is not None else ''))).strip()
    match = re.fullmatch(r'\s*([ivxlcdm]+)[.)]?(?:\s+(.+))?', raw, re.I)
    return (match.group(1).casefold() if match else None,
            (match.group(2) or '').strip() if match else raw)


def _heading_text(question, value):
    heading_id, raw_text = _heading_parts(value)
    options = []
    for key in ('options', 'headingOptions', 'headings'):
        if isinstance(question.get(key), list):
            options.extend(question[key])
    heading_map = question.get('headingMap')
    if isinstance(heading_map, dict):
        options.extend({'id': key, 'text': text} for key, text in heading_map.items())
    catalog = {}
    for option in options:
        label = option if isinstance(option, str) else next((option.get(k) for k in
            ('label', 'heading', 'title', 'content', 'description', 'name', 'value', 'text')
            if isinstance(option.get(k), str) and option.get(k)), '') if isinstance(option, dict) else ''
        option_id, option_text = _heading_parts(label)
        if isinstance(option, dict) and not option_id:
            option_id, _ = _heading_parts(option.get('roman') or option.get('key') or option.get('code') or option.get('id'))
        if option_id and option_text:
            catalog[option_id] = option_text
    if heading_id and heading_id in catalog:
        return _clean(catalog[heading_id])
    candidate = _clean(raw_text)
    if candidate in {_clean(text) for text in catalog.values()}:
        return candidate
    if heading_id and not raw_text and not catalog:
        raise StudentCommandError(409, "Heading catalog is unavailable")
    return candidate


def _score(private, answers):
    questions = private['questions']
    score = total = skipped = 0
    seen = set()
    index = 0
    while index < len(questions):
        question = questions[index]
        index += 1
        if not isinstance(question, dict):
            raise StudentCommandError(409, "Exam scoring is unavailable")
        qtype = str(question.get('type') or '').upper()
        if qtype == 'WRITING':
            continue
        qid = str(question.get('id') or '')
        if not qid or qid in seen or 'correctAnswer' not in question:
            raise StudentCommandError(409, "Exam scoring is unavailable")
        seen.add(qid)
        answer = answers.get(qid)
        correct = question['correctAnswer']
        if qtype == 'CHOICE_MULTIPLE':
            group = [question]
            while index < len(questions):
                next_question = questions[index]
                if (not isinstance(next_question, dict) or
                        next_question.get('type') != 'CHOICE_MULTIPLE' or
                        next_question.get('options', []) != question.get('options', []) or
                        next_question.get('passageIndex') != question.get('passageIndex')):
                    break
                next_id = str(next_question.get('id') or '')
                if not next_id or next_id in seen or 'correctAnswer' not in next_question:
                    raise StudentCommandError(409, "Exam scoring is unavailable")
                seen.add(next_id)
                group.append(next_question)
                index += 1
            def indexes(value):
                values = value if isinstance(value, list) else ([] if value in (None, '') else [value])
                parsed = set()
                for item in values:
                    try:
                        number = int(item)
                    except (TypeError, ValueError):
                        continue
                    if str(item).strip() == str(number) and number >= 0:
                        parsed.add(number)
                return parsed
            expected_set = set().union(*(indexes(q['correctAnswer']) for q in group))
            selected_set = set().union(*(indexes(answers.get(str(q['id']))) for q in group))
            if not expected_set:
                raise StudentCommandError(409, "Exam scoring is unavailable")
            points = max(1, len(expected_set))
            total += points
            skipped += max(0, points - len(selected_set))
            if len(selected_set) <= points and not selected_set.difference(expected_set):
                score += len(selected_set.intersection(expected_set))
            continue
        total += 1
        if answer is None or answer == '' or answer == []:
            skipped += 1
            continue
        if qtype == 'CHOICE':
            earned = answer == correct
        elif qtype == 'DRAG_DROP_HEADING':
            def heading_id(value):
                match = re.fullmatch(r'\s*([ivxlcdm]+)[.)]?(?:\s+.*)?', str(value), re.I)
                return match.group(1).casefold() if match else None
            answer_id, correct_id = heading_id(answer), heading_id(correct)
            earned = bool(answer_id and correct_id and answer_id == correct_id)
            if not earned:
                expected_text = _heading_text(question, correct)
                submitted_text = _heading_text(question, answer)
                earned = bool(submitted_text and submitted_text == expected_text)
        elif qtype in ('MATCHING', 'DRAG_DROP', 'MAP_DRAG', 'FLOW_DRAG'):
            earned = _clean(_resolve_option(question, answer)) in {
                _clean(_resolve_option(question, item)) for item in str(correct).split('/')}
        elif qtype in ('BLANK', 'SHORT_ANSWER', 'TRUE_FALSE', 'DIAGRAM_LABEL'):
            earned = str(answer).strip().casefold() in {
                str(item).strip().casefold() for item in str(correct).split('/')}
        else:
            raise StudentCommandError(409, "Exam scoring is unavailable")
        score += int(earned)
    return score, total, skipped


def submit_attempt(database, verified_uid, payload, run_transaction):
    uid = _identity(verified_uid)
    attempt_id = _identifier(payload, 'attemptId')
    revision = _revision(payload)
    supplied_answers = _answers(payload, required=False)

    def command(transaction):
        root_ref, root = _root(database, uid, transaction)
        attempt_ref, attempt = _owned_attempt(database, uid, attempt_id, transaction)
        answers = supplied_answers if supplied_answers is not None else attempt.get('answers', {})
        fingerprint = _fingerprint(answers)
        if attempt.get('status') == 'submitted':
            if fingerprint != attempt.get('submitFingerprint'):
                raise StudentCommandError(409, "Attempt is already submitted")
            return deepcopy(attempt['submitReceipt'])
        if attempt.get('status') != 'in_progress' or attempt.get('revision') != revision:
            raise StudentCommandError(409, "Stale attempt revision")
        exam = _entitled_exam(database, uid, attempt['examId'], transaction,
                              student_id=root['profile']['id'])
        quest_ids = attempt.get('questQuestionIds')
        if quest_ids is not None:
            questions = exam['questions']
            if (not isinstance(quest_ids, list) or not quest_ids or
                    [str(q.get('id')) for q in questions[:len(quest_ids)] if isinstance(q, dict)] != quest_ids):
                raise StudentCommandError(409, "Quest question selection is stale")
            exam = {**exam, 'questions': questions[:len(quest_ids)]}
        score, total, skipped = _score(exam, answers)
        now = int(time.time() * 1000)
        receipt = {'attemptId': attempt_id, 'examId': attempt['examId'], 'status': 'submitted',
                   'revision': revision + 1, 'score': score, 'total': total,
                   'skipped': skipped, 'submittedAt': now}
        result = {**receipt, 'id': attempt_id, 'quizId': attempt['examId'],
                  'studentId': root['profile']['id'], 'answers': deepcopy(answers)}
        if quest_ids is not None:
            result.update({'topicAssignmentId': attempt['questAssignmentId'],
                           'topicNodeId': attempt['questNodeId'],
                           'questQuestionIds': deepcopy(quest_ids)})
        existing_results = root.get('results', [])
        if not isinstance(existing_results, list):
            raise StudentCommandError(409, "Student results are invalid")
        transaction.update(attempt_ref, {'status': 'submitted', 'revision': revision + 1,
                                         'answers': deepcopy(answers), 'submittedAt': now,
                                         'submitFingerprint': fingerprint,
                                         'submitReceipt': deepcopy(receipt)})
        transaction.update(root_ref, {'results': [*existing_results, result]})
        return receipt

    return run_transaction(database, command)


def review_attempt(database, verified_uid, payload):
    uid = _identity(verified_uid)
    attempt_id = _identifier(payload, 'attemptId')
    _root(database, uid, None)
    _, attempt = _owned_attempt(database, uid, attempt_id, None)
    if attempt.get('status') != 'submitted':
        raise StudentCommandError(403, "Review is unavailable")
    exam_id = attempt.get('examId')
    if not isinstance(exam_id, str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,128}', exam_id):
        raise StudentCommandError(409, "Attempt is invalid")
    private = _read(database.document(f'ielts_workspace/trung_linh_data/quizzes/{exam_id}'))
    if (not isinstance(private, dict) or private.get('id') != exam_id or
            private.get('active') is not True or not isinstance(private.get('questions'), list)):
        raise StudentCommandError(409, "Review is unavailable")
    # Migration does not infer review rights from a submission. A teacher must
    # explicitly set this policy in the private exam before keys can be released.
    if private.get('answerReleasePolicy') != 'AFTER_SUBMISSION':
        raise StudentCommandError(403, "Review is unavailable")
    return {'attemptId': attempt_id, 'examId': exam_id,
            'correctAnswers': {str(q['id']): deepcopy(q['correctAnswer']) for q in private['questions']
                               if isinstance(q, dict) and q.get('id') is not None and 'correctAnswer' in q}}
