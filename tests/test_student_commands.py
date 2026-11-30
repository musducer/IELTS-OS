import copy
import unittest

from api import student_commands as commands


class Snapshot:
    def __init__(self, value):
        self.value = copy.deepcopy(value)
        self.exists = value is not None

    def to_dict(self):
        return copy.deepcopy(self.value)


class Reference:
    def __init__(self, db, path):
        self.db, self.path = db, path

    def get(self, transaction=None):
        self.db.reads.append(self.path)
        return Snapshot(self.db.rows.get(self.path))


class Transaction:
    def __init__(self, db):
        self.db = db

    def set(self, ref, value):
        self.db.rows[ref.path] = copy.deepcopy(value)

    def update(self, ref, value):
        self.db.rows[ref.path].update(copy.deepcopy(value))


class Database:
    def __init__(self):
        self.rows = {
            'ielts_students/a': {'ownerUid': 'a', 'schemaVersion': 1, 'profile': {'id': 'student-a'}, 'results': []},
            'ielts_students/a/exam_content/exam1': {'ownerUid': 'a', 'id': 'exam1', 'active': True},
            'ielts_private_exams/exam1': {'id': 'exam1', 'active': True, 'questions': [
                {'id': 'q1', 'type': 'CHOICE', 'correctAnswer': 'B'},
                {'id': 'q2', 'type': 'BLANK', 'correctAnswer': 'yes/Yes'},
            ]},
            'ielts_students/b': {'ownerUid': 'b', 'schemaVersion': 1, 'profile': {'id': 'student-b'}, 'results': []},
        }
        self.rows['ielts_workspace/trung_linh_data/quizzes/exam1'] = self.rows['ielts_private_exams/exam1']
        self.reads = []

    def document(self, path):
        return Reference(self, path)


def run_transaction(db, callback):
    return callback(Transaction(db))


class StudentCommandsTests(unittest.TestCase):
    def setUp(self):
        self.db = Database()
        self.start = {'examId': 'exam1', 'attemptId': 'attempt_123456'}

    def test_start_is_idempotent_and_scoped_to_verified_uid(self):
        first = commands.start_attempt(self.db, 'a', {**self.start, 'studentId': 'student-b'}, run_transaction)
        second = commands.start_attempt(self.db, 'a', self.start, run_transaction)
        self.assertEqual(first, second)
        self.assertEqual(self.db.rows['ielts_students/a']['attemptCounts']['exam1'], 1)
        self.assertEqual(self.db.rows['ielts_students/b']['results'], [])
        self.assertTrue(all('/b' not in path for path in self.db.reads))
        self.assertNotIn('correctAnswer', str(first))

    def test_inactive_or_unentitled_exam_fails_closed_before_private_read(self):
        self.db.rows['ielts_workspace/trung_linh_data/quizzes/exam1']['active'] = False
        with self.assertRaises(commands.StudentCommandError) as caught:
            commands.start_attempt(self.db, 'a', self.start, run_transaction)
        self.assertEqual(caught.exception.status_code, 409)
        self.assertNotIn('ielts_private_exams/exam1', self.db.reads)

    def test_newly_published_exam_can_start_without_projection_refresh(self):
        del self.db.rows['ielts_students/a/exam_content/exam1']
        receipt = commands.start_attempt(self.db, 'a', self.start, run_transaction)
        self.assertEqual(receipt['examId'], 'exam1')

    def test_malformed_specific_audience_does_not_match_student_id_substring(self):
        self.db.rows['ielts_workspace/trung_linh_data/quizzes/exam1']['audience'] = 'SPECIFIC'
        self.db.rows['ielts_workspace/trung_linh_data/quizzes/exam1']['targetStudentIds'] = 'student-a'
        with self.assertRaises(commands.StudentCommandError) as caught:
            commands.start_attempt(self.db, 'a', self.start, run_transaction)
        self.assertEqual(caught.exception.status_code, 403)

    def test_withdrawn_teacher_quiz_overrides_stale_private_copy(self):
        self.db.rows['ielts_workspace/trung_linh_data/quizzes/exam1'] = copy.deepcopy(self.db.rows['ielts_private_exams/exam1'])
        self.db.rows['ielts_workspace/trung_linh_data/quizzes/exam1']['active'] = False
        with self.assertRaises(commands.StudentCommandError) as caught:
            commands.start_attempt(self.db, 'a', self.start, run_transaction)
        self.assertEqual(caught.exception.status_code, 409)

    def test_submission_scores_current_teacher_key(self):
        commands.start_attempt(self.db, 'a', self.start, run_transaction)
        self.db.rows['ielts_workspace/trung_linh_data/quizzes/exam1'] = copy.deepcopy(self.db.rows['ielts_private_exams/exam1'])
        self.db.rows['ielts_workspace/trung_linh_data/quizzes/exam1']['questions'][0]['correctAnswer'] = 'C'
        result = commands.submit_attempt(self.db, 'a', {'attemptId': 'attempt_123456',
            'revision': 0, 'answers': {'q1': 'C', 'q2': 'no'}}, run_transaction)
        self.assertEqual(result['score'], 1)

    def test_autosave_replay_and_stale_revision(self):
        commands.start_attempt(self.db, 'a', self.start, run_transaction)
        request = {'attemptId': 'attempt_123456', 'revision': 0, 'answers': {'q1': 'B'}}
        saved = commands.autosave_attempt(self.db, 'a', request, run_transaction)
        self.assertEqual(saved['revision'], 1)
        self.assertEqual(commands.autosave_attempt(self.db, 'a', request, run_transaction), saved)
        with self.assertRaises(commands.StudentCommandError) as caught:
            commands.autosave_attempt(self.db, 'a', {**request, 'answers': {'q1': 'A'}}, run_transaction)
        self.assertEqual(caught.exception.status_code, 409)
        self.assertNotIn('correctAnswer', str(saved))

    def test_submit_scores_from_private_exam_once_without_coin_award(self):
        commands.start_attempt(self.db, 'a', self.start, run_transaction)
        payload = {'attemptId': 'attempt_123456', 'revision': 0,
                   'answers': {'q1': 'B', 'q2': 'Yes'}, 'score': 999, 'coinDelta': 1000,
                   'studentId': 'student-b'}
        result = commands.submit_attempt(self.db, 'a', payload, run_transaction)
        self.assertEqual((result['score'], result['total']), (2, 2))
        self.assertEqual(commands.submit_attempt(self.db, 'a', payload, run_transaction), result)
        self.assertEqual(len(self.db.rows['ielts_students/a']['results']), 1)
        self.assertEqual(self.db.rows['ielts_students/b']['results'], [])
        self.assertNotIn('correctAnswer', str(result))
        self.assertNotIn('coinDelta', str(self.db.rows['ielts_students/a']))

    def test_review_requires_submission(self):
        self.db.rows['ielts_private_exams/exam1']['answerReleasePolicy'] = 'AFTER_SUBMISSION'
        commands.start_attempt(self.db, 'a', self.start, run_transaction)
        with self.assertRaises(commands.StudentCommandError) as caught:
            commands.review_attempt(self.db, 'a', {'attemptId': 'attempt_123456'})
        self.assertEqual(caught.exception.status_code, 403)
        commands.submit_attempt(self.db, 'a', {'attemptId': 'attempt_123456', 'revision': 0,
                                               'answers': {'q1': 'A'}}, run_transaction)
        review = commands.review_attempt(self.db, 'a', {'attemptId': 'attempt_123456'})
        self.assertEqual(review['correctAnswers'], {'q1': 'B', 'q2': 'yes/Yes'})

    def test_review_policy_allows_submitted_standard_and_blocks_locked_hidden_or_unpassed_quest(self):
        commands.start_attempt(self.db, 'a', self.start, run_transaction)
        commands.submit_attempt(self.db, 'a', {'attemptId': 'attempt_123456', 'revision': 0,
                                               'answers': {'q1': 'A'}}, run_transaction)
        # Normal submitted exam is reviewable by default (returns keys, explanations, transcript, publicExam)
        review = commands.review_attempt(self.db, 'a', {'attemptId': 'attempt_123456'})
        self.assertEqual(review['correctAnswers'], {'q1': 'B', 'q2': 'yes/Yes'})
        self.assertIn('publicExam', review)
        self.assertNotIn('correctAnswer', str(review['publicExam']))
        # Explicit LOCKED / DISABLED policy denies review
        self.db.rows['ielts_workspace/trung_linh_data/quizzes/exam1']['answerReleasePolicy'] = 'LOCKED'
        with self.assertRaises(commands.StudentCommandError) as caught:
            commands.review_attempt(self.db, 'a', {'attemptId': 'attempt_123456'})
        self.assertEqual(caught.exception.status_code, 403)
        self.db.rows['ielts_workspace/trung_linh_data/quizzes/exam1']['answerReleasePolicy'] = 'DISABLED'
        with self.assertRaises(commands.StudentCommandError):
            commands.review_attempt(self.db, 'a', {'attemptId': 'attempt_123456'})
        self.db.rows['ielts_workspace/trung_linh_data/quizzes/exam1'].pop('answerReleasePolicy')
        # Hidden Real Exam result denies review
        self.db.rows['ielts_students/a']['results'][0]['hiddenFromStudent'] = True
        with self.assertRaises(commands.StudentCommandError) as caught_hidden:
            commands.review_attempt(self.db, 'a', {'attemptId': 'attempt_123456'})
        self.assertEqual(caught_hidden.exception.status_code, 403)
        # Historical migrated result (no attempt doc) can still be reviewed
        self.db.rows['ielts_students/a']['results'].append({
            'id': 'legacy_result_99', 'quizId': 'exam1', 'studentId': 'student-a', 'score': 2, 'total': 2,
        })
        legacy_review = commands.review_attempt(self.db, 'a', {'attemptId': 'legacy_result_99'})
        self.assertEqual(legacy_review['correctAnswers'], {'q1': 'B', 'q2': 'yes/Yes'})

    def test_private_audience_schedule_and_passcode_gate_start(self):
        exam = self.db.rows['ielts_private_exams/exam1']
        exam.update({'audience': 'SPECIFIC', 'targetStudentIds': ['someone-else']})
        with self.assertRaises(commands.StudentCommandError):
            commands.start_attempt(self.db, 'a', self.start, run_transaction)
        exam['targetStudentIds'] = ['student-a']
        exam['scheduledStart'] = '2099-01-01T00:00'
        with self.assertRaises(commands.StudentCommandError):
            commands.start_attempt(self.db, 'a', self.start, run_transaction)
        exam.pop('scheduledStart')
        exam['passcode'] = 'secret'
        with self.assertRaises(commands.StudentCommandError):
            commands.start_attempt(self.db, 'a', self.start, run_transaction)
        result = commands.start_attempt(self.db, 'a', {**self.start, 'passcode': 'secret'}, run_transaction)
        self.assertNotIn('secret', str(result))

    def test_migrated_results_count_toward_attempt_limit(self):
        self.db.rows['ielts_private_exams/exam1']['maxAttempts'] = 1
        self.db.rows['ielts_students/a']['results'] = [{'quizId': 'exam1', 'studentId': 'student-a'}]
        with self.assertRaises(commands.StudentCommandError) as caught:
            commands.start_attempt(self.db, 'a', self.start, run_transaction)
        self.assertEqual(caught.exception.status_code, 403)

    def test_consecutive_choice_multiple_questions_share_one_option_bank(self):
        self.db.rows['ielts_private_exams/exam1']['questions'] = [
            {'id': 'q1', 'type': 'CHOICE_MULTIPLE', 'options': ['A', 'B', 'C'], 'correctAnswer': [0]},
            {'id': 'q2', 'type': 'CHOICE_MULTIPLE', 'options': ['A', 'B', 'C'], 'correctAnswer': [2]},
        ]
        commands.start_attempt(self.db, 'a', self.start, run_transaction)
        receipt = commands.submit_attempt(self.db, 'a', {'attemptId': 'attempt_123456',
            'revision': 0, 'answers': {'q1': [2], 'q2': [0]}}, run_transaction)
        self.assertEqual((receipt['score'], receipt['total']), (2, 2))

    def test_unknown_question_type_fails_closed(self):
        self.db.rows['ielts_private_exams/exam1']['questions'] = [
            {'id': 'q1', 'type': 'NEW_TYPE', 'correctAnswer': 'x'}]
        commands.start_attempt(self.db, 'a', self.start, run_transaction)
        with self.assertRaises(commands.StudentCommandError) as caught:
            commands.submit_attempt(self.db, 'a', {'attemptId': 'attempt_123456',
                'revision': 0, 'answers': {'q1': 'x'}}, run_transaction)
        self.assertEqual(caught.exception.status_code, 409)
        self.assertEqual(self.db.rows['ielts_students/a']['results'], [])

    def test_practice_mode_is_not_limited_by_exam_attempt_count(self):
        self.db.rows['ielts_private_exams/exam1'].update({'deliveryMode': 'practice', 'maxAttempts': 1})
        self.db.rows['ielts_students/a']['results'] = [{'quizId': 'exam1', 'studentId': 'student-a'}]
        receipt = commands.start_attempt(self.db, 'a', self.start, run_transaction)
        self.assertEqual(receipt['status'], 'in_progress')

    def test_choice_uses_exact_value(self):
        self.db.rows['ielts_private_exams/exam1']['questions'] = [
            {'id': 'q1', 'type': 'CHOICE', 'correctAnswer': 'B'}]
        commands.start_attempt(self.db, 'a', self.start, run_transaction)
        receipt = commands.submit_attempt(self.db, 'a', {'attemptId': 'attempt_123456',
            'revision': 0, 'answers': {'q1': 'b'}}, run_transaction)
        self.assertEqual(receipt['score'], 0)

    def test_heading_roman_id_matches_textual_label(self):
        self.db.rows['ielts_private_exams/exam1']['questions'] = [
            {'id': 'q1', 'type': 'DRAG_DROP_HEADING', 'correctAnswer': 'iv'}]
        commands.start_attempt(self.db, 'a', self.start, run_transaction)
        receipt = commands.submit_attempt(self.db, 'a', {'attemptId': 'attempt_123456',
            'revision': 0, 'answers': {'q1': 'IV. Different heading'}}, run_transaction)
        self.assertEqual(receipt['score'], 1)

    def test_heading_text_resolves_against_catalog(self):
        self.db.rows['ielts_private_exams/exam1']['questions'] = [
            {'id': 'q1', 'type': 'DRAG_DROP_HEADING', 'correctAnswer': 'iv',
             'options': ['iv. Different heading', 'v. Another heading']}]
        commands.start_attempt(self.db, 'a', self.start, run_transaction)
        receipt = commands.submit_attempt(self.db, 'a', {'attemptId': 'attempt_123456',
            'revision': 0, 'answers': {'q1': 'Different heading'}}, run_transaction)
        self.assertEqual(receipt['score'], 1)

    def test_diagram_label_and_drag_variants_match_frontend(self):
        self.db.rows['ielts_private_exams/exam1']['questions'] = [
            {'id': 'q1', 'type': 'DIAGRAM_LABEL', 'correctAnswer': 'left/LEFT SIDE'},
            {'id': 'q2', 'type': 'DRAG_DROP', 'correctAnswer': 'B/C',
             'options': ['A. Wrong', 'B. Right', 'C. Also right']}]
        commands.start_attempt(self.db, 'a', self.start, run_transaction)
        receipt = commands.submit_attempt(self.db, 'a', {'attemptId': 'attempt_123456',
            'revision': 0, 'answers': {'q1': 'LEFT SIDE', 'q2': 'C'}}, run_transaction)
        self.assertEqual(receipt['score'], 2)

    def test_choice_multiple_partial_credit_and_overselect_match_frontend(self):
        self.db.rows['ielts_workspace/trung_linh_data/quizzes/exam1']['questions'] = [
            {'id': 'q1', 'type': 'CHOICE_MULTIPLE', 'options': ['A', 'B', 'C', 'D', 'E'], 'correctAnswer': [0, 2]},
        ]
        commands.start_attempt(self.db, 'a', {'examId': 'exam1', 'attemptId': 'att_partial'}, run_transaction)
        partial = commands.submit_attempt(self.db, 'a', {'attemptId': 'att_partial',
            'revision': 0, 'answers': {'q1': [0, 3]}}, run_transaction)
        self.assertEqual((partial['score'], partial['total'], partial['skipped']), (1, 2, 0))
        self.db.rows['ielts_workspace/trung_linh_data/quizzes/exam1']['maxAttempts'] = 5
        commands.start_attempt(self.db, 'a', {'examId': 'exam1', 'attemptId': 'att_over'}, run_transaction)
        over = commands.submit_attempt(self.db, 'a', {'attemptId': 'att_over',
            'revision': 0, 'answers': {'q1': [0, 1, 2]}}, run_transaction)
        self.assertEqual((over['score'], over['total']), (0, 2))

    def test_matching_and_heading_catalog_index_fallback_match_frontend(self):
        self.db.rows['ielts_workspace/trung_linh_data/quizzes/exam1']['questions'] = [
            {'id': 'q1', 'type': 'MATCHING', 'options': ['A. Cost / benefit', 'B. Other'], 'correctAnswer': 'A'},
            {'id': 'q2', 'type': 'DRAG_DROP_HEADING', 'options': ['Early history', 'Modern impact'], 'correctAnswer': 'ii'},
        ]
        commands.start_attempt(self.db, 'a', self.start, run_transaction)
        receipt = commands.submit_attempt(self.db, 'a', {'attemptId': 'attempt_123456',
            'revision': 0, 'answers': {'q1': 'Cost / benefit\u200b', 'q2': 'Modern impact'}}, run_transaction)
        self.assertEqual((receipt['score'], receipt['total']), (2, 2))

    def test_writing_exam_submission_sets_pending_band_and_grading(self):
        self.db.rows['ielts_workspace/trung_linh_data/quizzes/exam1'].update({
            'type': 'Writing',
            'questions': [{'id': 'writing_task_1', 'type': 'WRITING'}, {'id': 'writing_task_2', 'type': 'WRITING'}],
        })
        commands.start_attempt(self.db, 'a', self.start, run_transaction)
        receipt = commands.submit_attempt(self.db, 'a', {'attemptId': 'attempt_123456',
            'revision': 0, 'answers': {'writing_task_1': 'Essay 1 text', 'writing_task_2': 'Essay 2 text'}}, run_transaction)
        self.assertEqual((receipt['score'], receipt['total'], receipt['band']), (0, 0, 'Pending'))
        saved = self.db.rows['ielts_students/a']['results'][0]
        self.assertEqual(saved['writingGrading']['status'], 'awaiting_grading')

    def test_submit_awards_exam_complete_and_early_bonus_when_mechanisms_configured(self):
        self.db.rows['ielts_students/a']['profile']['coins'] = 100
        self.db.rows['ielts_students/a']['rewardMechanisms'] = [
            {'event': 'EXAM_COMPLETE', 'coins': 50, 'enabled': True},
            {'event': 'EXAM_EARLY_HIGH', 'coins': 150, 'enabled': True},
        ]
        self.db.rows['ielts_workspace/trung_linh_data/quizzes/exam1']['scheduledEnd'] = '2099-01-01T00:00'
        commands.start_attempt(self.db, 'a', self.start, run_transaction)
        receipt = commands.submit_attempt(self.db, 'a', {'attemptId': 'attempt_123456',
            'revision': 0, 'answers': {'q1': 'B', 'q2': 'Yes'}}, run_transaction)
        self.assertEqual(receipt['awardedCoins'], 200)
        self.assertEqual(self.db.rows['ielts_students/a']['profile']['coins'], 300)


if __name__ == '__main__':
    unittest.main()
