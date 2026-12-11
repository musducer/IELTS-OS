import unittest
from unittest.mock import patch
from starlette.testclient import TestClient
from api import index


class _Snapshot:
    def __init__(self, data): self._data = data
    @property
    def exists(self): return self._data is not None
    def to_dict(self): return self._data


class _Document:
    def __init__(self, database, path): self.database, self.path = database, path
    def get(self):
        self.database.reads.append(self.path)
        return _Snapshot(self.database.rows.get(self.path))
    def collection(self, name): return _Collection(self.database, self.path + '/' + name)


class _Collection:
    def __init__(self, database, path): self.database, self.path = database, path
    def stream(self):
        self.database.reads.append(self.path + '/*')
        return [_Snapshot(value) for path, value in self.database.rows.items() if path.startswith(self.path + '/')]


class _Database:
    def __init__(self, rows): self.rows, self.reads = rows, []
    def document(self, path): return _Document(self, path)


class StudentBootstrapTests(unittest.TestCase):
    def test_token_uid_only_and_no_answer_keys(self):
        database = _Database({
            'ielts_students/a': {'schemaVersion': 1, 'ownerUid': 'a', 'profile': {'id': 's-a', 'email': 'a@test.invalid'}, 'history': [], 'results': []},
            'ielts_students/a/exam_content/q1': {'id': 'q1', 'ownerUid': 'a', 'active': True, 'questions': [{'id': '1', 'text': 'Choose', 'answer': 'SECRET', 'options': ['A', 'B']}]},
            'ielts_workspace/trung_linh_data/quizzes/q1': {'id': 'q1', 'active': True, 'audience': 'ALL', 'questions': [{'id': '1', 'text': 'Choose', 'correctAnswer': 'SECRET', 'options': ['A', 'B']}]},
            'ielts_students/b': {'schemaVersion': 1, 'ownerUid': 'b', 'profile': {'id': 's-b', 'email': 'b@test.invalid'}},
        })
        with patch.object(index, '_verify_api_request_guard', return_value={'uid': 'a', 'email': 'a@test.invalid'}), patch.object(index, '_firebase_admin_firestore_client', return_value=database):
            with TestClient(index.app) as client:
                response = client.get('/api/student/bootstrap', headers={'Authorization': 'Bearer synthetic'})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()['profile']['id'], 's-a')
        exam = response.json()['exams'][0]
        self.assertEqual(exam['id'], 'q1')
        self.assertTrue(exam['contentDeferred'])
        self.assertEqual(exam['questionCount'], 1)
        self.assertFalse(exam['passcodeRequired'])
        self.assertNotIn('questions', exam)
        self.assertNotIn('SECRET', response.text)
        self.assertTrue(all('/b' not in path for path in database.reads))

    def test_missing_migration_fails_closed(self):
        with patch.object(index, '_verify_api_request_guard', return_value={'uid': 'a', 'email': 'a@test.invalid'}), patch.object(index, '_firebase_admin_firestore_client', return_value=_Database({})):
            with TestClient(index.app) as client:
                response = client.get('/api/student/bootstrap', headers={'Authorization': 'Bearer synthetic'})
        self.assertEqual(response.status_code, 409)

    def test_owner_mismatch_fails_closed(self):
        database = _Database({'ielts_students/a': {'schemaVersion': 1, 'ownerUid': 'b', 'profile': {'id': 's-b'}}})
        with patch.object(index, '_verify_api_request_guard', return_value={'uid': 'a', 'email': 'a@test.invalid'}), patch.object(index, '_firebase_admin_firestore_client', return_value=database):
            with TestClient(index.app) as client:
                response = client.get('/api/student/bootstrap', headers={'Authorization': 'Bearer synthetic'})
        self.assertEqual(response.status_code, 409)
        self.assertEqual(database.reads, ['ielts_students/a'])

    def test_anonymous_request_is_rejected(self):
        with TestClient(index.app) as client:
            response = client.get('/api/student/bootstrap')
        self.assertEqual(response.status_code, 401)

    def test_poisoned_owner_document_cannot_leak_another_students_result(self):
        database = _Database({'ielts_students/a': {'schemaVersion': 1, 'ownerUid': 'a',
            'profile': {'id': 's-a'}, 'history': [], 'results': [{'id': 'foreign', 'studentId': 's-b', 'answers': ['private']} ]}})
        with patch.object(index, '_verify_api_request_guard', return_value={'uid': 'a', 'email': 'a@test.invalid'}), patch.object(index, '_firebase_admin_firestore_client', return_value=database):
            with TestClient(index.app) as client:
                response = client.get('/api/student/bootstrap', headers={'Authorization': 'Bearer synthetic'})
        self.assertEqual(response.status_code, 409)
        self.assertNotIn('private', response.text)

    def test_student_feature_projection_and_foreign_schedule_guard(self):
        own = {'schemaVersion': 1, 'ownerUid': 'a', 'profile': {'id': 's-a'}, 'history': [], 'results': [],
               'schedules': [{'id': 'lesson', 'studentId': 's-a'}], 'announcement': 'Welcome',
               'giftCatalog': [{'id': 'gift', 'price': 5}]}
        database = _Database({'ielts_students/a': own})
        with patch.object(index, '_verify_api_request_guard', return_value={'uid': 'a'}), patch.object(index, '_firebase_admin_firestore_client', return_value=database):
            with TestClient(index.app) as client:
                response = client.get('/api/student/bootstrap', headers={'Authorization': 'Bearer synthetic'})
                self.assertEqual(response.status_code, 200, response.text)
                self.assertEqual(response.json()['giftCatalog'][0]['price'], 5)
                self.assertEqual(response.json()['announcement'], 'Welcome')
                own['schedules'].append({'id': 'foreign', 'studentId': 's-b', 'note': 'private'})
                denied = client.get('/api/student/bootstrap', headers={'Authorization': 'Bearer synthetic'})
        self.assertEqual(denied.status_code, 409)
        self.assertNotIn('private', denied.text)

    def test_withdrawn_exam_is_not_served_from_stale_projection(self):
        database = _Database({
            'ielts_students/a': {'schemaVersion': 1, 'ownerUid': 'a', 'profile': {'id': 's-a'}, 'history': [], 'results': []},
            'ielts_students/a/exam_content/q1': {'id': 'q1', 'ownerUid': 'a', 'active': True},
            'ielts_workspace/trung_linh_data/quizzes/q1': {'id': 'q1', 'active': False, 'questions': [{'correctAnswer': 'SECRET'}]},
        })
        with patch.object(index, '_verify_api_request_guard', return_value={'uid': 'a'}), patch.object(index, '_firebase_admin_firestore_client', return_value=database):
            with TestClient(index.app) as client:
                response = client.get('/api/student/bootstrap', headers={'Authorization': 'Bearer synthetic'})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()['exams'], [])
        self.assertNotIn('SECRET', response.text)

    def test_new_teacher_published_exam_is_visible_without_stale_projection(self):
        database = _Database({
            'ielts_students/a': {'schemaVersion': 1, 'ownerUid': 'a', 'profile': {'id': 's-a'}, 'history': [], 'results': []},
            'ielts_workspace/trung_linh_data/quizzes/new': {'id': 'new', 'active': True, 'audience': 'SPECIFIC',
                'targetStudentIds': ['s-a'], 'questions': [{'id': '1', 'text': 'Question', 'correctAnswer': 'SECRET'}]},
        })
        with patch.object(index, '_verify_api_request_guard', return_value={'uid': 'a'}), patch.object(index, '_firebase_admin_firestore_client', return_value=database):
            with TestClient(index.app) as client:
                response = client.get('/api/student/bootstrap', headers={'Authorization': 'Bearer synthetic'})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual([exam['id'] for exam in response.json()['exams']], ['new'])
        self.assertEqual(response.json()['exams'][0].get('targetStudentIds'), ['s-a'])
        self.assertNotIn('SECRET', response.text)

    def test_passcode_protected_exam_content_requires_passcode(self):
        database = _Database({
            'ielts_students/a': {'schemaVersion': 1, 'ownerUid': 'a', 'profile': {'id': 's-a'}, 'history': [], 'results': []},
            'ielts_workspace/trung_linh_data/quizzes/locked': {'id': 'locked', 'title': 'Locked', 'active': True,
                'audience': 'ALL', 'passcode': '1234', 'questions': [{'id': 'q', 'type': 'CHOICE_MULTIPLE', 'text': 'PRIVATE PROMPT',
                    'options': ['A', 'B', 'C', 'D', 'E'], 'correctAnswer': [1, 3, 4]}]},
        })
        with patch.object(index, '_verify_api_request_guard', return_value={'uid': 'a'}), patch.object(index, '_firebase_admin_firestore_client', return_value=database):
            with TestClient(index.app) as client:
                bootstrap = client.get('/api/student/bootstrap', headers={'Authorization': 'Bearer synthetic'})
                denied = client.post('/api/student/exams/locked/content', json={'passcode': 'bad'}, headers={'Authorization': 'Bearer synthetic'})
                allowed = client.post('/api/student/exams/locked/content', json={'passcode': '1234'}, headers={'Authorization': 'Bearer synthetic'})
        self.assertEqual(bootstrap.status_code, 200, bootstrap.text)
        self.assertEqual(bootstrap.json()['exams'][0]['title'], 'Locked')
        self.assertNotIn('PRIVATE PROMPT', bootstrap.text)
        self.assertEqual(denied.status_code, 403)
        self.assertNotIn('PRIVATE PROMPT', denied.text)
        self.assertEqual(allowed.status_code, 200, allowed.text)
        self.assertIn('PRIVATE PROMPT', allowed.text)
        self.assertEqual(allowed.json()['questions'][0]['scoringUnitCount'], 3)
        self.assertNotIn('correctAnswer', allowed.text)


if __name__ == '__main__': unittest.main()
