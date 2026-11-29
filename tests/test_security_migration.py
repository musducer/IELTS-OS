import copy
import unittest
from tools.prepare_security_migration import build_plan


def fixture():
    return {'workspace': {'students': [{'id': 'a', 'email': 'a@example.test'}, {'id': 'b', 'email': 'b@example.test'}],
        'history': [{'studentId': 'a', 'notes': 'private-a'}, {'studentId': 'b', 'notes': 'private-b'}],
        'quizResults': [{'id': 'r-a', 'studentId': 'a'}, {'id': 'r-b', 'studentId': 'b'}]},
        'users': [{'uid': 'uid-a', 'email': 'a@example.test'}, {'uid': 'uid-b', 'email': 'b@example.test'}],
        'quizzes': [{'id': 'q', 'active': True, 'questions': [{'id': '1', 'correctAnswer': 'private-key', 'explanation': 'private-explanation'}],
                     'sections': [{'questions': [{'correctAnswer': 1}]}]}]}


class SecurityMigrationTests(unittest.TestCase):
    def test_unknown_and_manual_explanation_fields_are_private(self):
        p = fixture()
        p['quizzes'][0]['questions'][0].update(manualExplanation='secret', futureAnswerKey='secret')
        safe = build_plan(p)['documents']['ielts_students/uid-a/exam_content/q']['questions'][0]
        self.assertNotIn('manualExplanation', safe)
        self.assertNotIn('futureAnswerKey', safe)

    def test_duplicate_student_identity_is_rejected(self):
        p = fixture(); p['workspace']['students'][1]['id'] = 'a'
        with self.assertRaises(ValueError): build_plan(p)

    def test_duplicate_quiz_identity_is_rejected(self):
        p = fixture(); p['quizzes'].append(copy.deepcopy(p['quizzes'][0]))
        with self.assertRaises(ValueError): build_plan(p)

    def test_duplicate_draft_destination_is_rejected(self):
        p = fixture(); p['drafts'] = [{'id': 'draft', 'ownerEmail': 'a@example.test'}] * 2
        with self.assertRaises(ValueError): build_plan(p)

    def test_private_data_and_nested_keys_are_not_in_student_view(self):
        p = build_plan(fixture())
        a = p['documents']['ielts_students/uid-a']
        self.assertEqual([r['id'] for r in a['results']], ['r-a'])
        self.assertEqual([r['notes'] for r in a['history']], ['private-a'])
        public = p['documents']['ielts_students/uid-a/exam_content/q']
        self.assertNotIn('correctAnswer', public['questions'][0])
        self.assertNotIn('explanation', public['questions'][0])
        self.assertNotIn('correctAnswer', public['sections'][0]['questions'][0])
        self.assertEqual(p['documents']['ielts_private_exams/q']['questions'][0]['correctAnswer'], 'private-key')

    def test_missing_mapping_fails_before_returning_partial_plan(self):
        p = fixture(); p['users'].pop()
        with self.assertRaises(ValueError): build_plan(p)

    def test_deterministic_non_destructive_and_does_not_mutate_source(self):
        src = fixture(); before = copy.deepcopy(src)
        first, second = build_plan(src), build_plan(src)
        self.assertEqual(src, before); self.assertEqual(first['planSha256'], second['planSha256'])
        self.assertEqual(first['deletes'], [])

    def test_specific_and_unpublished_exam_not_exposed(self):
        p = fixture(); p['quizzes'][0].update(audience='SPECIFIC', targetStudentIds=['a'])
        result = build_plan(p)
        self.assertNotIn('ielts_students/uid-b/exam_content/q', result['documents'])
        self.assertNotIn('targetStudentIds', result['documents']['ielts_students/uid-a/exam_content/q'])
        p['quizzes'][0]['active'] = False
        self.assertNotIn('ielts_students/uid-a/exam_content/q', build_plan(p)['documents'])
