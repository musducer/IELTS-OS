import copy
import unittest
from types import SimpleNamespace

from api.student_projection_refresh import ProjectionRefreshError, refresh_student_projections


class Snapshot:
    def __init__(self, path, value):
        self.reference = SimpleNamespace(path=path)
        self.id = path.rsplit('/', 1)[-1]
        self.exists = value is not None
        self.value = copy.deepcopy(value)

    def to_dict(self):
        return copy.deepcopy(self.value)


class Ref:
    def __init__(self, db, path): self.db, self.path = db, path
    def get(self, transaction=None): return Snapshot(self.path, self.db.docs.get(self.path))
    def collection(self, name): return Collection(self.db, self.path + '/' + name)


class Collection:
    def __init__(self, db, path): self.db, self.path = db, path
    def stream(self, transaction=None):
        prefix = self.path + '/'
        return [Snapshot(path, value) for path, value in sorted(self.db.docs.items())
                if path.startswith(prefix) and '/' not in path[len(prefix):]]


class Transaction:
    def __init__(self, db): self.db, self.pending = db, copy.deepcopy(db.docs)
    def set(self, ref, value): self.pending[ref.path] = copy.deepcopy(value)
    def update(self, ref, value): self.pending[ref.path] = {**self.pending[ref.path], **copy.deepcopy(value)}
    def commit(self): self.db.docs = self.pending


class Database:
    def __init__(self, docs): self.docs = copy.deepcopy(docs)
    def document(self, path): return Ref(self, path)
    def collection(self, path): return Collection(self, path)
    def transaction(self): return Transaction(self)


class Auth:
    def __init__(self, users, teacher=True): self.users, self.teacher = users, teacher
    def get_user(self, uid): return SimpleNamespace(uid=uid, custom_claims={'teacher': self.teacher})
    def get_user_by_email(self, email):
        uid = self.users[email]
        return SimpleNamespace(uid=uid, email=email)


def fixture():
    workspace = {'students': [{'id': 'a', 'email': 'a@example.test', 'name': 'Teacher edit'}, {'id': 'b', 'email': 'b@example.test'}],
                 'topicAssignments': [], 'realExamPackages': [], 'giftCatalog': [{'id': 'new', 'name': 'New'}]}
    docs = {'ielts_workspace/trung_linh_data': workspace,
            'ielts_workspace/trung_linh_data/quizzes/q': {'id': 'q', 'active': True, 'title': 'Updated'},
            'ielts_students/uid-a': {'schemaVersion': 1, 'ownerUid': 'uid-a', 'profile': {'id': 'a', 'name': 'Old', 'coins': 99},
                                     'results': [{'id': 'r'}], 'receipts': {'paid': True},
                                     'questProgress': [{'studentId': 'a', 'currentStreak': 9}],
                                     'giftCatalog': [{'id': 'old'}]},
            'ielts_students/uid-b': {'schemaVersion': 1, 'ownerUid': 'uid-b', 'profile': {'id': 'b'}},
            'ielts_students/uid-a/exam_content/old': {'schemaVersion': 1, 'ownerUid': 'uid-a', 'active': True, 'title': 'Old'}}
    return Database(docs), Auth({'a@example.test': 'uid-a', 'b@example.test': 'uid-b'})


class ProjectionRefreshTests(unittest.TestCase):
    def test_teacher_refresh_preserves_server_state_and_revokes_stale_exam(self):
        db, auth = fixture()
        summary = refresh_student_projections(db, auth, 'teacher-uid')
        a = db.docs['ielts_students/uid-a']
        self.assertEqual(a['profile']['coins'], 99)
        self.assertEqual(a['profile']['name'], 'Teacher edit')
        self.assertEqual(a['results'], [{'id': 'r'}])
        self.assertEqual(a['receipts'], {'paid': True})
        self.assertEqual(a['questProgress'][0]['currentStreak'], 9)
        self.assertEqual(a['giftCatalog'], [{'id': 'new', 'name': 'New'}])
        self.assertEqual(db.docs['ielts_students/uid-a/exam_content/q']['title'], 'Updated')
        self.assertEqual(db.docs['ielts_students/uid-a/exam_content/old'],
                         {'schemaVersion': 1, 'ownerUid': 'uid-a', 'active': False, 'revoked': True})
        self.assertEqual(summary['staleExamContentIds'], ['ielts_students/uid-a/exam_content/old'])
        self.assertEqual(refresh_student_projections(db, auth, 'teacher-uid')['writes'], 0)

    def test_unclaimed_teacher_and_duplicate_auth_uid_fail_before_writes(self):
        db, auth = fixture(); before = copy.deepcopy(db.docs)
        auth.teacher = False
        with self.assertRaises(ProjectionRefreshError): refresh_student_projections(db, auth, 'teacher-uid')
        self.assertEqual(db.docs, before)
        auth.teacher = True; auth.users['b@example.test'] = 'uid-a'
        with self.assertRaises(ValueError): refresh_student_projections(db, auth, 'teacher-uid')
        self.assertEqual(db.docs, before)
