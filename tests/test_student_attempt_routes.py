import unittest
from unittest.mock import patch
from starlette.testclient import TestClient
from api import index
from api import student_commands
from api import student_rewards


class StudentAttemptRouteTests(unittest.TestCase):
    def test_start_uses_verified_uid_not_payload_uid(self):
        database = object()
        with patch.object(index, '_verify_api_request_guard', return_value={'uid': 'uid-a', 'email': 'a@test.invalid'}), \
             patch.object(index, '_firebase_admin_firestore_client', return_value=database), \
             patch.object(student_commands, 'start_attempt', return_value={'attemptId': 'att-1'}) as command:
            with TestClient(index.app) as client:
                response = client.post('/api/student/attempts/start', json={'examId': 'q1', 'attemptId': 'att-1', 'uid': 'uid-b'},
                                       headers={'Authorization': 'Bearer synthetic'})
        self.assertEqual(response.status_code, 200, response.text)
        command.assert_called_once_with(database, 'uid-a', {'examId': 'q1', 'attemptId': 'att-1', 'uid': 'uid-b'}, index._run_firestore_transaction)

    def test_anonymous_attempt_start_rejected(self):
        with TestClient(index.app) as client:
            response = client.post('/api/student/attempts/start', json={'examId': 'q1', 'attemptId': 'att-1'})
        self.assertEqual(response.status_code, 401)

    def test_reward_route_uses_verified_uid(self):
        database = object()
        with patch.object(index, '_verify_api_request_guard', return_value={'uid': 'uid-a'}), \
             patch.object(index, '_firebase_admin_firestore_client', return_value=database), \
             patch.object(student_rewards, 'purchase_reward', return_value={'coins': 5}) as command:
            with TestClient(index.app) as client:
                response = client.post('/api/student/rewards/purchase', json={'requestId': 'request-12345', 'itemId': 'gift', 'uid': 'uid-b', 'price': 0},
                                       headers={'Authorization': 'Bearer synthetic'})
        self.assertEqual(response.status_code, 200, response.text)
        command.assert_called_once_with(database, 'uid-a', {'requestId': 'request-12345', 'itemId': 'gift', 'uid': 'uid-b', 'price': 0}, index._run_firestore_transaction)


if __name__ == '__main__': unittest.main()
