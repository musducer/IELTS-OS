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
            'ielts_students/b': {'schemaVersion': 1, 'ownerUid': 'b', 'profile': {'id': 's-b', 'email': 'b@test.invalid'}},
        })
        with patch.object(index, '_verify_api_request_guard', return_value={'uid': 'a', 'email': 'a@test.invalid'}), patch.object(index, '_firebase_admin_firestore_client', return_value=database):
            with TestClient(index.app) as client:
                response = client.get('/api/student/bootstrap', headers={'Authorization': 'Bearer synthetic'})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()['profile']['id'], 's-a')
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


if __name__ == '__main__': unittest.main()
