import unittest
from unittest.mock import patch
from starlette.testclient import TestClient
from api import index
from api import student_commands
from api import student_rewards
from api import student_quest
from api import student_projection_refresh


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

    def test_quest_package_arena_and_profile_routes_use_verified_uid(self):
        database = object()
        cases = [
            ('/api/student/quest/start', student_quest, 'start_quest_node', {'assignmentId': 'a1', 'nodeId': 'n1', 'attemptId': 'att1'}),
            ('/api/student/quest/complete', student_quest, 'complete_quest_node', {'attemptId': 'att1', 'requestId': 'req1'}),
            ('/api/student/packages/start', student_quest, 'start_package_attempt', {'packageId': 'p1', 'packageAttemptId': 'pa1'}),
            ('/api/student/arena/heartbeat', student_quest, 'arena_heartbeat', {'requestId': 'hb1', 'attemptId': 'att1'}),
            ('/api/student/arena/stop', student_quest, 'arena_stop', {'requestId': 'st1'}),
            ('/api/student/rewards/gacha', student_rewards, 'spin_gacha', {'requestId': 'g1'}),
            ('/api/student/rewards/review', student_rewards, 'claim_review_reward', {'requestId': 'r1', 'resultId': 'res1'}),
            ('/api/student/rewards/vocab-game', student_rewards, 'award_vocab_game', {'requestId': 'v1', 'correctCount': 5}),
            ('/api/student/rewards/notifications/ack-all', student_rewards, 'acknowledge_notifications_all', {'requestId': 'n1'}),
            ('/api/student/profile/ack-debt', student_rewards, 'acknowledge_debt', {'requestId': 'd1'}),
            ('/api/student/profile/session', student_rewards, 'update_session_presence', {'requestId': 's1'}),
            ('/api/student/profile/error-dna', student_rewards, 'save_error_dna', {'requestId': 'e1', 'errorDna': {'signature': 'x'}}),
        ]
        with patch.object(index, '_verify_api_request_guard', return_value={'uid': 'uid-a'}), \
             patch.object(index, '_firebase_admin_firestore_client', return_value=database), \
             patch.object(index, '_reserve_request_budget'):
            with TestClient(index.app) as client:
                for path, mod, fn_name, body in cases:
                    with patch.object(mod, fn_name, return_value={'ok': True}) as fn:
                        resp = client.post(path, json=body, headers={'Authorization': 'Bearer synthetic'})
                        self.assertEqual(resp.status_code, 200, f'{path}: {resp.text}')
                        fn.assert_called_once_with(database, 'uid-a', body, index._run_firestore_transaction)

    def test_teacher_projection_refresh_route_invokes_refresh_for_teacher(self):
        database, auth_client = object(), object()
        with patch.object(index, '_verify_api_request_guard', return_value={'uid': 'teacher-1'}), \
             patch.object(index, '_reserve_request_budget'), \
             patch.object(index, '_firebase_admin_firestore_client', return_value=database), \
             patch.object(index, '_firebase_admin_auth_client', return_value=auth_client), \
             patch.object(student_projection_refresh, 'refresh_student_projections', return_value={'writes': 2}) as refresh:
            with TestClient(index.app) as client:
                resp = client.post('/api/teacher/projections/refresh', json={}, headers={'Authorization': 'Bearer synthetic'})
        self.assertEqual(resp.status_code, 200, resp.text)
        refresh.assert_called_once_with(database, auth_client, 'teacher-1', include_exam_copies=False)


if __name__ == '__main__': unittest.main()
