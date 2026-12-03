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
    if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9_.:-]{1,128}", value):
        _invalid(f"Invalid {key}")
    if value in ('.', '..') or '/' in value:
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
        if not isinstance(answer, (str, int, float, bool, list)) or (isinstance(answer, str) and len(answer) > 25000):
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


def _is_writing_exam(exam):
    return 'writ' in str(exam.get('type') or '').lower()


def _entitled_exam(database, uid, exam_id, transaction, student_id=None, passcode=None,
                   starting=False, bypass_schedule_passcode=False, allow_container_inactive=False):
    # Live teacher content is the authority for publication, policy, and scoring.
    # A per-UID exam projection may lag a new publish or a withdrawal.
    private = _read(database.document(f'ielts_workspace/trung_linh_data/quizzes/{exam_id}'), transaction)
    if (not isinstance(private, dict) or private.get('id') != exam_id or
            (private.get('active') is not True and not allow_container_inactive) or
            not isinstance(private.get('questions'), list)):
        raise StudentCommandError(409, "Exam is not ready")
    if not allow_container_inactive:
        audience = private.get('audience', 'ALL')
        if audience not in ('ALL', 'SPECIFIC'):
            raise StudentCommandError(409, "Exam audience is invalid")
        if audience == 'SPECIFIC':
            targets = private.get('targetStudentIds')
            if not isinstance(targets, list) or student_id not in targets:
                raise StudentCommandError(403, "Exam is unavailable")
    if starting and not bypass_schedule_passcode:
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


def _verify_package_receipt(database, uid, package_id, package_attempt_id, exam_id, transaction):
    receipt = _read(database.document(f'ielts_students/{uid}/questReceipts/{package_attempt_id}'), transaction)
    response = receipt.get('response') if isinstance(receipt, dict) else None
    if (not isinstance(receipt, dict) or receipt.get('ownerUid') != uid or
            not isinstance(response, dict) or response.get('packageId') != package_id or
            response.get('packageAttemptId') != package_attempt_id or
            exam_id not in (response.get('quizIds') or [])):
        raise StudentCommandError(403, "Package attempt is unavailable")
    return response


def read_exam_content(database, verified_uid, payload):
    uid = _identity(verified_uid)
    exam_id = _identifier(payload, 'examId')
    _, root = _root(database, uid, None)
    bypass = False
    package_id = payload.get('realExamPackageId')
    package_attempt_id = payload.get('realExamAttemptId')
    if package_id and package_attempt_id:
        _identifier(payload, 'realExamPackageId')
        _identifier(payload, 'realExamAttemptId')
        _verify_package_receipt(database, uid, package_id, package_attempt_id, exam_id, None)
        bypass = True
    exam = _entitled_exam(database, uid, exam_id, None,
                          student_id=root['profile']['id'], passcode=payload.get('passcode'),
                          starting=True, bypass_schedule_passcode=bypass, allow_container_inactive=bypass)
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
    package_id = _identifier(payload, 'realExamPackageId') if payload.get('realExamPackageId') else None
    package_attempt_id = _identifier(payload, 'realExamAttemptId') if payload.get('realExamAttemptId') else None
    if bool(package_id) != bool(package_attempt_id):
        _invalid("Invalid real exam package context")

    def command(transaction):
        root_ref, root = _root(database, uid, transaction)
        attempt_ref = _attempt_ref(database, uid, attempt_id)
        existing = _read(attempt_ref, transaction)
        if existing is not None:
            if existing.get('ownerUid') != uid or existing.get('examId') != exam_id:
                raise StudentCommandError(409, "Attempt ID is already in use")
            return deepcopy(existing['startReceipt'])
        package_context = None
        if package_id and package_attempt_id:
            pkg_response = _verify_package_receipt(database, uid, package_id, package_attempt_id, exam_id, transaction)
            pkg_row = next((item for item in (root.get('realExamPackages') or [])
                            if isinstance(item, dict) and item.get('id') == package_id), None)
            quiz_ids = pkg_response.get('quizIds') or []
            package_context = {
                'realExamPackageId': package_id,
                'realExamPackageTitle': str((pkg_row or {}).get('title') or ''),
                'realExamAttemptId': package_attempt_id,
                'realExamOrderIndex': quiz_ids.index(exam_id),
                'testTakerId': str(pkg_response.get('testTakerId') or ''),
            }
        exam = _entitled_exam(database, uid, exam_id, transaction,
                              student_id=root['profile']['id'], passcode=payload.get('passcode'),
                              starting=True, bypass_schedule_passcode=bool(package_context),
                              allow_container_inactive=bool(package_context))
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
                                     if isinstance(item, dict) and item.get('quizId') == exam_id
                                     and not item.get('topicAssignmentId') and not item.get('realExamPackageId')))
        practice = (exam.get('deliveryMode') == 'practice' or
                    exam.get('practiceMode') is True or
                    (exam.get('deliveryMode') not in ('exam', 'practice') and
                     exam.get('audioMode') == 'practice' and
                     re.search(r'listen|integrated', str(exam.get('type') or ''), re.I)))
        policy = exam.get('examPolicy') if isinstance(exam.get('examPolicy'), dict) else {}
        limit = policy.get('maxAttempts', exam.get('maxAttempts', 1))
        if not practice and not package_context and (type(limit) is not int or limit < 1):
            raise StudentCommandError(409, "Exam attempt policy is invalid")
        if not practice and not package_context and previous >= limit:
            raise StudentCommandError(403, "Attempt limit reached")
        now = int(time.time() * 1000)
        receipt = {'attemptId': attempt_id, 'examId': exam_id, 'revision': 0,
                   'status': 'in_progress', 'startedAt': now}
        attempt_doc = {**receipt, 'ownerUid': uid, 'answers': {}, 'startReceipt': deepcopy(receipt)}
        if package_context:
            attempt_doc.update(package_context)
        transaction.set(attempt_ref, attempt_doc)
        if not package_context:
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
        _, root = _root(database, uid, transaction)
        attempt_ref, attempt = _owned_attempt(database, uid, attempt_id, transaction)
        if attempt.get('status') != 'in_progress':
            raise StudentCommandError(409, "Attempt is already submitted")
        if (attempt.get('revision') == revision + 1 and
                attempt.get('lastAutosaveFingerprint') == fingerprint and
                attempt.get('lastAutosaveRevision') == revision):
            return deepcopy(attempt['autosaveReceipt'])
        if attempt.get('revision') != revision:
            raise StudentCommandError(409, "Stale attempt revision")
        _entitled_exam(database, uid, attempt['examId'], transaction,
                       student_id=root['profile']['id'],
                       allow_container_inactive=bool(attempt.get('questAssignmentId') or attempt.get('realExamPackageId')))
        receipt = {'attemptId': attempt_id, 'revision': revision + 1,
                   'status': 'in_progress'}
        transaction.update(attempt_ref, {'answers': answers, 'revision': revision + 1,
                                         'lastAutosaveRevision': revision,
                                         'lastAutosaveFingerprint': fingerprint,
                                         'autosaveReceipt': deepcopy(receipt),
                                         'updatedAt': int(time.time() * 1000)})
        return receipt

    return run_transaction(database, command)


# --- Scoring parity with App.template.tsx (getQuizScoreSummary & isSingleQuestionCorrect) ---

def _normalize_answer_spacing(value):
    text = str(value if value is not None else '')
    text = re.sub(r'<[^>]+>', ' ', text)
    text = re.sub(r'&(?:nbsp|ensp|emsp|thinsp);', ' ', text, flags=re.I)
    text = re.sub(r'&#(?:160|8194|8195|8201|8239);', ' ', text)
    text = html.unescape(text)
    text = re.sub(r'[\u200B-\u200D\uFEFF\u2060]', '', text)
    text = re.sub(r'[\u00A0\u1680\u180E\u2000-\u200A\u202F\u205F\u3000]', ' ', text)
    return re.sub(r'\s+', ' ', text).strip()


def _clean_option_answer_text(value):
    spaced = _normalize_answer_spacing(value)
    stripped = re.sub(r'^\s*[A-Ka-k][.)]\s*(?=\S)', '', spaced)
    stripped = re.sub(r'^\s*[A-Ka-k]\s+(?=\S)', '', stripped).strip()
    return stripped or re.sub(r'[.)]$', '', spaced).strip()


def _clean(value):
    return _clean_option_answer_text(value).casefold()


def _resolve_option(question, value):
    raw = str(value if value is not None else '').strip()
    options = question.get('options') if isinstance(question.get('options'), list) else []
    if not raw:
        return raw
    if not options:
        return _clean_option_answer_text(raw)
    if raw.isdigit():
        index = int(raw)
        if 0 <= index < len(options):
            return _clean_option_answer_text(options[index])
    if re.fullmatch(r'[A-Za-z]', raw):
        index = ord(raw.upper()) - 65
        if 0 <= index < len(options):
            return _clean_option_answer_text(options[index])
    cleaned = _clean_option_answer_text(raw)
    cleaned_cf = cleaned.casefold()
    for option in options:
        option_text = _clean_option_answer_text(option)
        if option_text.casefold() == cleaned_cf:
            return option_text
    return cleaned


def _to_roman(number):
    n = max(1, int(number))
    lookup = ((1000, 'm'), (900, 'cm'), (500, 'd'), (400, 'cd'), (100, 'c'), (90, 'xc'),
              (50, 'l'), (40, 'xl'), (10, 'x'), (9, 'ix'), (5, 'v'), (4, 'iv'), (1, 'i'))
    out = []
    for unit, roman in lookup:
        while n >= unit:
            out.append(roman)
            n -= unit
    return ''.join(out)


def _heading_plain_text(value):
    text = str(value if value is not None else '')
    text = re.sub(r'<[^>]*>', ' ', text)
    text = re.sub(r'&nbsp;', ' ', text, flags=re.I)
    text = re.sub(r'&amp;', '&', text, flags=re.I)
    text = html.unescape(text)
    return re.sub(r'\s+', ' ', text).strip()


def _normalize_heading_id(value):
    raw = str(value if value is not None else '').strip()
    match = re.fullmatch(r'\s*([ivxlcdm]+)[.)]?(?:\s+.*)?', raw, re.I)
    return match.group(1).casefold() if match else ''


def _strip_heading_prefix(value):
    return re.sub(r'^\s*[ivxlcdm]+[.)]?\s*', '', _heading_plain_text(value), flags=re.I).strip()


def _heading_option_meta(option, index):
    if isinstance(option, str):
        fields = [option]
        explicit_sources = []
    elif isinstance(option, dict):
        fields = [option.get(k) for k in (
            'label', 'heading', 'title', 'content', 'description', 'name', 'value', 'text',
            'headingText', 'displayText', 'labelText', 'answerText', 'roman', 'key', 'code',
        )]
        explicit_sources = [option.get(k) for k in ('roman', 'key', 'code', 'id')]
    else:
        fields = [option]
        explicit_sources = []
    candidates = [_heading_plain_text(v) for v in fields if v is not None]
    candidates = [c for c in candidates if c]
    coded = next((c for c in candidates if re.match(r'^\s*[ivxlcdm]+(?:[.)]\s*|\s+)', c, re.I)), None)
    code_match = re.match(r'^\s*([ivxlcdm]+)(?:[.)]\s*|\s+)(.*)$', coded, re.I) if coded else None
    explicit_id = next((str(v).strip() for v in explicit_sources
                        if v is not None and re.fullmatch(r'[ivxlcdm]+', str(v).strip(), re.I)), None)
    labels = [re.sub(r'^\s*[ivxlcdm]+(?:[.)]\s*|\s+)', '', c, flags=re.I).strip() for c in candidates]
    labels = [c for c in labels if c and not re.fullmatch(r'[ivxlcdm]+', c, re.I)]
    best_label = max(labels, key=len) if labels else ''
    return {
        'id': _normalize_heading_id((code_match.group(1) if code_match else None) or explicit_id or _to_roman(index + 1)),
        'text': best_label or (code_match.group(2).strip() if code_match else ''),
    }


def _heading_catalog(question):
    catalog = {}
    metadata = question.get('metadata') if isinstance(question.get('metadata'), dict) else {}
    option_lists = [
        question.get('options'), question.get('headingOptions'), question.get('headings'),
        metadata.get('headingOptions'), metadata.get('headings'),
    ]
    for source_map in (question.get('headingMap'), metadata.get('headingMap')):
        if isinstance(source_map, dict):
            option_lists.append([{'id': key, 'text': text} for key, text in source_map.items()])
    for options in option_lists:
        if not isinstance(options, list):
            continue
        for idx, option in enumerate(options):
            meta = _heading_option_meta(option, idx)
            if not meta['id']:
                continue
            prior = catalog.get(meta['id'])
            if not prior or len(meta['text']) > len(prior['text']):
                catalog[meta['id']] = meta
    return catalog


def _heading_text(question, value):
    raw = _heading_plain_text(value)
    catalog = _heading_catalog(question)
    heading_id = _normalize_heading_id(raw)
    if heading_id and heading_id in catalog:
        return _clean(catalog[heading_id]['text'])
    plain = _strip_heading_prefix(raw)
    plain_cf = _clean(plain)
    for entry in catalog.values():
        if _clean(_strip_heading_prefix(entry['text'])) == plain_cf and plain_cf:
            return _clean(entry['text'])
    if heading_id and not plain and not catalog:
        raise StudentCommandError(409, "Heading catalog is unavailable")
    return _clean(plain or raw)


def _get_ielts_band(score, total=40, skill='Reading'):
    if not total or total <= 0:
        return 'N/A'
    norm = ((score or 0) / total) * 40
    if 'listen' in str(skill or '').lower():
        for cutoff, band in ((39, 9.0), (37, 8.5), (35, 8.0), (32, 7.5), (30, 7.0),
                             (26, 6.5), (23, 6.0), (18, 5.5), (16, 5.0), (13, 4.5),
                             (10, 4.0), (6, 3.5), (4, 3.0)):
            if norm >= cutoff:
                return band
        return 'N/A'
    for cutoff, band in ((39, 9.0), (37, 8.5), (35, 8.0), (33, 7.5), (30, 7.0),
                         (27, 6.5), (23, 6.0), (19, 5.5), (15, 5.0), (13, 4.5),
                         (10, 4.0), (8, 3.5), (6, 3.0), (4, 2.5)):
        if norm >= cutoff:
            return band
    return 'N/A'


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
                        str(next_question.get('type') or '').upper() != 'CHOICE_MULTIPLE' or
                        (next_question.get('options') or []) != (question.get('options') or []) or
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
                    if isinstance(item, bool):
                        continue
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
            # Matches App.template.tsx getChoiceMultipleOutcome: cap selections at points,
            # award 1 point per correctly chosen option (partial credit for IELTS Choose TWO/THREE).
            if len(selected_set) <= points:
                score += len(selected_set.intersection(expected_set))
            continue
        total += 1
        if answer is None or answer == '' or answer == []:
            skipped += 1
            continue
        if qtype == 'CHOICE':
            earned = type(answer) is type(correct) and type(answer) is not bool and answer == correct
        elif qtype == 'MATCHING':
            earned = _clean(_resolve_option(question, answer)) == _clean(_resolve_option(question, correct))
        elif qtype == 'DRAG_DROP_HEADING':
            answer_id, correct_id = _normalize_heading_id(answer), _normalize_heading_id(correct)
            earned = bool(answer_id and correct_id and answer_id == correct_id)
            if not earned:
                expected_text = _heading_text(question, correct)
                submitted_text = _heading_text(question, answer)
                earned = bool(submitted_text and submitted_text == expected_text)
        elif qtype in ('DRAG_DROP', 'MAP_DRAG', 'FLOW_DRAG'):
            submitted_drag = _resolve_option(question, answer).strip().casefold()
            earned = submitted_drag in {
                _resolve_option(question, item).strip().casefold() for item in str(correct).split('/')}
        elif qtype in ('BLANK', 'SHORT_ANSWER', 'TRUE_FALSE', 'DIAGRAM_LABEL'):
            earned = str(answer).strip().casefold() in {
                str(item).strip().casefold() for item in str(correct).split('/')}
        else:
            raise StudentCommandError(409, "Exam scoring is unavailable")
        score += int(earned)
    return score, total, skipped


def _mechanism_coins(root, event):
    mechanisms = root.get('rewardMechanisms')
    if not isinstance(mechanisms, list):
        return 0
    for item in mechanisms:
        if isinstance(item, dict) and str(item.get('event') or '').upper() == event and item.get('enabled') is True:
            coins = item.get('coins')
            if type(coins) is int and 0 < coins <= 10000:
                return coins
    return 0


def _sanitize_submit_meta(payload):
    duration = payload.get('durationSeconds')
    duration_secs = duration if type(duration) is int and 0 <= duration <= 86400 else 0
    cheat = payload.get('cheatCount')
    cheat_count = cheat if type(cheat) is int and 0 <= cheat <= 999 else 0
    flagged_raw = payload.get('flaggedQuestions')
    flagged = [str(item)[:128] for item in flagged_raw[:200] if isinstance(item, str)] if isinstance(flagged_raw, list) else []
    scratchpad = str(payload.get('scratchpad') or '')[:50000] if isinstance(payload.get('scratchpad'), str) else ''
    return duration_secs, cheat_count, flagged, scratchpad


def submit_attempt(database, verified_uid, payload, run_transaction):
    uid = _identity(verified_uid)
    attempt_id = _identifier(payload, 'attemptId')
    revision = _revision(payload)
    supplied_answers = _answers(payload, required=False)
    duration_secs, cheat_count, flagged, scratchpad = _sanitize_submit_meta(payload)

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
                              student_id=root['profile']['id'],
                              allow_container_inactive=bool(attempt.get('questAssignmentId') or attempt.get('realExamPackageId')))
        quest_ids = attempt.get('questQuestionIds')
        if quest_ids is not None:
            questions = exam['questions']
            if (not isinstance(quest_ids, list) or not quest_ids or
                    [str(q.get('id')) for q in questions[:len(quest_ids)] if isinstance(q, dict)] != quest_ids):
                raise StudentCommandError(409, "Quest question selection is stale")
            exam = {**exam, 'questions': questions[:len(quest_ids)]}
        writing_exam = _is_writing_exam(exam)
        score, total, skipped = (0, 0, 0) if writing_exam else _score(exam, answers)
        band = 'Pending' if writing_exam else _get_ielts_band(score, total, exam.get('type'))
        now = int(time.time() * 1000)
        vn_tz = timezone(timedelta(hours=7))
        vn_now_str = datetime.fromtimestamp(now / 1000, vn_tz).strftime('%H:%M:%S %d/%m/%Y')
        started_at = attempt.get('startedAt', now)
        vn_start_str = datetime.fromtimestamp(started_at / 1000, vn_tz).strftime('%H:%M:%S %d/%m/%Y')

        # Server-authoritative completion coins for standard (non-Quest, non-Package) exams.
        awarded_coins = 0
        profile = deepcopy(root['profile'])
        is_package = bool(attempt.get('realExamPackageId'))
        if quest_ids is None and not is_package and isinstance(root.get('rewardMechanisms'), list):
            awarded_coins = _mechanism_coins(root, 'EXAM_COMPLETE')
            if exam.get('scheduledEnd'):
                try:
                    diff_hours = (_scheduled_ms(exam['scheduledEnd']) - now) / (1000 * 3600)
                    if diff_hours >= 24:
                        awarded_coins += _mechanism_coins(root, 'EXAM_EARLY_HIGH')
                    elif diff_hours >= 12:
                        awarded_coins += _mechanism_coins(root, 'EXAM_EARLY')
                except StudentCommandError:
                    pass
            if awarded_coins > 0:
                current_coins = profile.get('coins', 0)
                if type(current_coins) is int and current_coins >= 0:
                    profile['coins'] = current_coins + awarded_coins
                else:
                    awarded_coins = 0

        receipt = {'attemptId': attempt_id, 'examId': attempt['examId'], 'status': 'submitted',
                   'revision': revision + 1, 'score': score, 'total': total,
                   'skipped': skipped, 'band': band, 'submittedAt': now}
        if awarded_coins > 0:
            receipt['awardedCoins'] = awarded_coins
            receipt['coins'] = profile['coins']
        result = {
            **receipt,
            'id': attempt_id,
            'quizId': attempt['examId'],
            'quizTitle': str(exam.get('title') or ''),
            'studentId': root['profile']['id'],
            'studentName': str(root['profile'].get('name') or ''),
            'date': vn_now_str,
            'startTime': vn_start_str,
            'endTime': vn_now_str,
            'durationSeconds': duration_secs,
            'cheatCount': cheat_count,
            'flaggedQuestions': flagged,
            'scratchpad': scratchpad,
            'isRead': False,
            'answers': deepcopy(answers),
        }
        if writing_exam:
            result['submissionId'] = attempt_id
            result['writingGrading'] = {
                'status': 'awaiting_grading',
                'taskScores': {},
                'correctedAnswers': {},
                'comments': [],
            }
        if quest_ids is not None:
            result.update({'topicAssignmentId': attempt['questAssignmentId'],
                           'topicNodeId': attempt['questNodeId'],
                           'questQuestionIds': deepcopy(quest_ids)})
        if is_package:
            result.update({
                'hiddenFromStudent': True,
                'realExamPackageId': attempt['realExamPackageId'],
                'realExamPackageTitle': attempt.get('realExamPackageTitle', ''),
                'realExamAttemptId': attempt['realExamAttemptId'],
                'realExamOrderIndex': attempt.get('realExamOrderIndex', 0),
                'testTakerId': attempt.get('testTakerId', ''),
            })
        existing_results = root.get('results', [])
        if not isinstance(existing_results, list):
            raise StudentCommandError(409, "Student results are invalid")
        # Read teacher workspace BEFORE any transaction writes (Firestore requires reads before writes).
        ws_ref = database.document('ielts_workspace/trung_linh_data')
        ws = _read(ws_ref, transaction)
        root_update = {'results': [*existing_results, result]}
        if awarded_coins > 0:
            root_update['profile'] = profile
        transaction.update(attempt_ref, {'status': 'submitted', 'revision': revision + 1,
                                         'answers': deepcopy(answers), 'submittedAt': now,
                                         'submitFingerprint': fingerprint,
                                         'submitReceipt': deepcopy(receipt)})
        transaction.update(root_ref, root_update)
        # Mirror submitted result (and earned coins) into teacher workspace so teacher sees live submissions & Writing essays immediately.
        if isinstance(ws, dict):
            ws_update = {}
            ws_results = ws.get('quizResults')
            if isinstance(ws_results, list):
                if not any(isinstance(r, dict) and str(r.get('id') or '') == attempt_id for r in ws_results):
                    ws_update['quizResults'] = [result, *ws_results]
            if awarded_coins > 0 and isinstance(ws.get('students'), list):
                sid = root['profile']['id']
                ws_update['students'] = [
                    {**s, 'coins': profile['coins']} if isinstance(s, dict) and str(s.get('id') or '') == sid else s
                    for s in ws['students']
                ]
            if ws_update:
                transaction.update(ws_ref, ws_update)
        return receipt

    return run_transaction(database, command)


def review_attempt(database, verified_uid, payload):
    uid = _identity(verified_uid)
    attempt_id = _identifier(payload, 'attemptId')
    _, root = _root(database, uid, None)
    attempt = _read(_attempt_ref(database, uid, attempt_id), None)
    result_row = next((item for item in (root.get('results') or [])
                       if isinstance(item, dict) and str(item.get('id') or '') == attempt_id), None)
    if attempt is not None:
        if attempt.get('ownerUid') != uid or attempt.get('attemptId') != attempt_id:
            raise StudentCommandError(404, "Attempt not found")
        if attempt.get('status') != 'submitted':
            raise StudentCommandError(403, "Review is unavailable")
        exam_id = attempt.get('examId')
    elif result_row is not None:
        if str(result_row.get('studentId') or '') != root['profile']['id']:
            raise StudentCommandError(404, "Attempt not found")
        exam_id = result_row.get('quizId')
    else:
        raise StudentCommandError(404, "Attempt not found")

    if not isinstance(exam_id, str) or not re.fullmatch(r'[A-Za-z0-9_.:-]{1,128}', exam_id) or '/' in exam_id:
        raise StudentCommandError(409, "Attempt is invalid")
    if isinstance(result_row, dict) and result_row.get('hiddenFromStudent') is True:
        raise StudentCommandError(403, "Review is unavailable")
    # Quest attempts require passing the node threshold before answers/explanations are released.
    is_quest = bool((attempt and attempt.get('questAssignmentId')) or
                    (isinstance(result_row, dict) and result_row.get('topicAssignmentId')))
    if is_quest:
        passed = isinstance(result_row, dict) and result_row.get('questPassed') is True
        if not passed:
            for row in (root.get('questProgress') or []):
                if not isinstance(row, dict):
                    continue
                for items in (row.get('attempts') or {}).values():
                    if isinstance(items, list) and any(
                        isinstance(a, dict) and str(a.get('resultId') or a.get('id') or '') == attempt_id and a.get('passed') is True
                        for a in items
                    ):
                        passed = True
                        break
        if not passed:
            raise StudentCommandError(403, "Review is unavailable")

    private = _read(database.document(f'ielts_workspace/trung_linh_data/quizzes/{exam_id}'))
    if (not isinstance(private, dict) or private.get('id') != exam_id or
            (private.get('active') is not True and not is_quest) or not isinstance(private.get('questions'), list)):
        raise StudentCommandError(409, "Review is unavailable")
    if private.get('answerReleasePolicy') in ('LOCKED', 'DISABLED'):
        raise StudentCommandError(403, "Review is unavailable")

    quest_ids = None
    if attempt and isinstance(attempt.get('questQuestionIds'), list):
        quest_ids = set(str(qid) for qid in attempt['questQuestionIds'])
    elif isinstance(result_row, dict) and isinstance(result_row.get('questQuestionIds'), list):
        quest_ids = set(str(qid) for qid in result_row['questQuestionIds'])

    questions = [q for q in private['questions']
                 if isinstance(q, dict) and q.get('id') is not None
                 and (quest_ids is None or str(q['id']) in quest_ids)]
    correct_answers = {str(q['id']): deepcopy(q['correctAnswer']) for q in questions if 'correctAnswer' in q}
    explanation_fields = ('explanation', 'teacherExplanation', 'manualExplanation', 'evidence', 'trap', 'audioTimestamp')
    explanations = {
        str(q['id']): {k: deepcopy(q[k]) for k in explanation_fields if k in q and q[k] is not None}
        for q in questions
        if any(k in q and q[k] is not None for k in explanation_fields)
    }
    sections = [
        {k: deepcopy(sec[k]) for k in ('id', 'title', 'label', 'transcript', 'passage', 'audioUrl') if k in sec}
        for sec in (private.get('sections') or []) if isinstance(sec, dict)
    ]
    try:
        from api.student_read_model import public_exam
    except ImportError:
        from student_read_model import public_exam
    return {
        'attemptId': attempt_id,
        'examId': exam_id,
        'publicExam': public_exam({**private, 'questions': questions}),
        'correctAnswers': correct_answers,
        'explanations': explanations,
        'transcript': str(private.get('transcript') or ''),
        'sections': sections,
    }
