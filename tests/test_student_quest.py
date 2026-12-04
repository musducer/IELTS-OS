import copy
import unittest

from api import student_quest as quest
from api import student_commands as commands


class Snapshot:
    def __init__(self, value): self.value, self.exists = copy.deepcopy(value), value is not None
    def to_dict(self): return copy.deepcopy(self.value)


class Ref:
    def __init__(self, db, path): self.db, self.path = db, path
    def get(self, transaction=None):
        self.db.reads.append(self.path)
        return Snapshot(self.db.rows.get(self.path))


class Tx:
    def __init__(self, db): self.db = db
    def set(self, ref, row): self.db.rows[ref.path] = copy.deepcopy(row)
    def update(self, ref, row): self.db.rows[ref.path].update(copy.deepcopy(row))


class DB:
    def __init__(self):
        self.reads = []
        self.rows = {
            'ielts_students/a': {'ownerUid': 'a', 'schemaVersion': 1, 'profile': {'id': 'student-a'},
                'packageAttemptCounts': {'pkg1': 0}, 'topicAssignments': [{'id': 'assignment1'}],
                'questProgress': [], 'results': [],
                'realExamPackages': [{'id': 'pkg1', 'active': True,
                    'quizIds': ['exam1'], 'maxAttempts': 1}], 'liveSessions': []},
            'ielts_students/b': {'ownerUid': 'b', 'schemaVersion': 1, 'profile': {'id': 'student-b'}},
            'ielts_private_packages/pkg1': {'id': 'pkg1', 'active': True, 'audience': 'SPECIFIC',
                'targetStudentIds': ['student-a'], 'quizIds': ['exam1'], 'maxAttempts': 1,
                'passcode': 'pass'},
            'ielts_students/a/exam_content/exam1': {'id': 'exam1', 'ownerUid': 'a', 'active': True},
            'ielts_workspace/trung_linh_data/quizzes/exam1': {'id': 'exam1', 'active': True,
                'questions': [{'id': 'q1', 'type': 'CHOICE', 'correctAnswer': 'B'},
                              {'id': 'q2', 'type': 'BLANK', 'correctAnswer': 'yes'}]},
            'ielts_students/a/attempts/attempt_123': {'attemptId': 'attempt_123', 'ownerUid': 'a',
                'examId': 'exam1', 'status': 'in_progress', 'answers': {'q1': 'B'}},
            'ielts_workspace/trung_linh_data': {'topicAssignments': [{'id': 'assignment1',
                'audience': 'ALL', 'nodes': [{'id': 'node1', 'testId': 'exam1',
                    'questionCount': 1, 'passingThresholdPercent': 100, 'mode': 'practice'}],
                'rewards': []}]},
        }
    def document(self, path): return Ref(self, path)


def run_tx(db, callback): return callback(Tx(db))


class QuestBoundaryTests(unittest.TestCase):
    def setUp(self): self.db = DB()

    def test_package_start_uses_private_policy_and_idempotent_count(self):
        payload = {'packageId': 'pkg1', 'packageAttemptId': 'package_attempt_123',
                   'passcode': 'pass', 'studentId': 'student-b', 'maxAttempts': 99}
        first = quest.start_package_attempt(self.db, 'a', payload, run_tx)
        self.assertEqual(quest.start_package_attempt(self.db, 'a', payload, run_tx), first)
        self.assertEqual(self.db.rows['ielts_students/a']['packageAttemptCounts']['pkg1'], 1)
        self.assertTrue(all('/b' not in path for path in self.db.reads))
        with self.assertRaises(quest.QuestCommandError):
            quest.start_package_attempt(self.db, 'a', {**payload,
                'packageAttemptId': 'package_attempt_456'}, run_tx)

    def test_package_missing_private_policy_fails_closed(self):
        self.db.rows.pop('ielts_private_packages/pkg1')
        with self.assertRaises(quest.QuestCommandError):
            quest.start_package_attempt(self.db, 'a', {'packageId': 'pkg1',
                'packageAttemptId': 'package_attempt_123'}, run_tx)

    def test_arena_heartbeat_is_derived_from_own_attempt_and_stop_is_idempotent(self):
        self.db.rows['ielts_workspace/live_arena'] = {'sessions': []}
        payload = {'requestId': 'heartbeat_request_123', 'attemptId': 'attempt_123',
                   'studentId': 'student-b', 'answeredCount': 999, 'totalQ': 1}
        first = quest.arena_heartbeat(self.db, 'a', payload, run_tx)
        self.assertEqual(quest.arena_heartbeat(self.db, 'a', payload, run_tx), first)
        self.assertEqual((first['answeredCount'], first['totalQ']), (1, 2))
        self.assertEqual(self.db.rows['ielts_students/a']['liveSessions'][0]['studentId'], 'student-a')
        self.assertEqual(self.db.rows['ielts_workspace/live_arena']['sessions'][0]['studentId'], 'student-a')
        stop = {'requestId': 'stop_request_123'}
        quest.arena_stop(self.db, 'a', stop, run_tx)
        quest.arena_stop(self.db, 'a', stop, run_tx)
        self.assertEqual(self.db.rows['ielts_students/a']['liveSessions'], [])
        self.assertEqual(self.db.rows['ielts_workspace/live_arena']['sessions'], [])

    def test_arena_progress_uses_multiple_selection_scoring_units(self):
        exam = self.db.rows['ielts_workspace/trung_linh_data/quizzes/exam1']
        exam['questions'] = [
            {'id': 'multi', 'type': 'CHOICE_MULTIPLE', 'options': ['A', 'B', 'C', 'D', 'E'],
             'correctAnswer': [1, 3, 4]},
            {'id': 'single', 'type': 'BLANK', 'correctAnswer': 'yes'},
        ]
        self.db.rows['ielts_students/a/attempts/attempt_123']['answers'] = {'multi': [1, 3, 3]}
        result = quest.arena_heartbeat(self.db, 'a',
            {'requestId': 'heartbeat_multi_123', 'attemptId': 'attempt_123'}, run_tx)
        self.assertEqual((result['answeredCount'], result['totalQ'], result['progressPct']), (2, 4, 50.0))

    def test_arena_progress_keeps_legacy_section_boundary(self):
        exam = self.db.rows['ielts_workspace/trung_linh_data/quizzes/exam1']
        exam['questions'] = [
            {'id': 'first', 'type': 'CHOICE_MULTIPLE', 'options': ['A', 'B'], 'correctAnswer': [1]},
            {'id': 'second', 'type': 'CHOICE_MULTIPLE', 'options': ['A', 'B'], 'correctAnswer': [1]},
        ]
        exam['sections'] = [{'questions': [exam['questions'][0]]}, {'questions': [exam['questions'][1]]}]
        self.db.rows['ielts_students/a/attempts/attempt_123']['answers'] = {'first': [1], 'second': [1]}
        result = quest.arena_heartbeat(self.db, 'a',
            {'requestId': 'heartbeat_sections_123', 'attemptId': 'attempt_123'}, run_tx)
        self.assertEqual((result['answeredCount'], result['totalQ']), (2, 2))

    def test_quest_progression_fails_closed_without_server_launch_context(self):
        with self.assertRaises(quest.QuestCommandError) as caught:
            quest.complete_quest_node(self.db, 'a', {'attemptId': 'attempt_123',
                'requestId': 'quest_reject_123', 'score': 999, 'rewardCoins': 999}, run_tx)
        self.assertEqual(caught.exception.status_code, 409)
        self.assertEqual(self.db.rows['ielts_students/a']['questProgress'], [])

    def test_quest_launch_seals_question_subset_and_completion_uses_server_score(self):
        self.db.rows['ielts_students/a']['questProgress'] = []
        started = quest.start_quest_node(self.db, 'a', {'assignmentId': 'assignment1',
            'nodeId': 'node1', 'attemptId': 'quest_attempt_123', 'score': 999}, run_tx)
        self.assertEqual(started['questionIds'], ['q1'])
        submitted = commands.submit_attempt(self.db, 'a', {'attemptId': 'quest_attempt_123',
            'revision': 0, 'answers': {'q1': 'B', 'q2': 'no'}, 'score': 999}, run_tx)
        self.assertEqual((submitted['score'], submitted['total']), (1, 1))
        completed = quest.complete_quest_node(self.db, 'a', {'attemptId': 'quest_attempt_123',
            'requestId': 'quest_complete_123', 'score': 999, 'rewardCoins': 999}, run_tx)
        self.assertTrue(completed['passed'])
        self.assertEqual(quest.complete_quest_node(self.db, 'a', {'attemptId': 'quest_attempt_123',
            'requestId': 'quest_complete_123'}, run_tx), completed)
        self.assertEqual(self.db.rows['ielts_students/a']['questProgress'][0]['completedNodeIds'], ['node1'])

    def test_quest_rewards_and_review_gating_are_server_authoritative(self):
        self.db.rows['ielts_students/a']['profile'].update({
            'coins': 50,
            'inventory': {'consumables': {}, 'permanents': [], 'revokedPermanents': ['Danh hiệu: Bị Thu Hồi']},
        })
        self.db.rows['ielts_students/a']['giftCatalog'] = [
            {'id': 't1', 'name': 'Danh hiệu: Cao Thủ Reading', 'kind': 'permanent', 'enabled': True},
            {'id': 't2', 'name': 'Danh hiệu: Bị Thu Hồi', 'kind': 'permanent', 'enabled': True},
            {'id': 'm1', 'name': '1 Hộp Milo', 'kind': 'consumable', 'enabled': True},
        ]
        self.db.rows['ielts_workspace/trung_linh_data']['topicAssignments'][0]['rewards'] = [
            {'id': 'r1', 'type': 'milestone', 'targetValue': 1, 'rewardType': 'coins', 'rewardValue': '100'},
            {'id': 'r2', 'type': 'milestone', 'targetValue': 1, 'rewardType': 'permanent_gift', 'rewardValue': 'Danh hiệu: Cao Thủ Reading'},
            {'id': 'r3', 'type': 'milestone', 'targetValue': 1, 'rewardType': 'permanent_gift', 'rewardValue': 'Danh hiệu: Bị Thu Hồi'},
            {'id': 'r4', 'type': 'streak', 'targetValue': 1, 'rewardType': 'consumable_gift', 'rewardValue': '1 Hộp Milo', 'rewardQuantity': 2},
        ]
        quest.start_quest_node(self.db, 'a', {'assignmentId': 'assignment1', 'nodeId': 'node1', 'attemptId': 'q_att_reward'}, run_tx)
        commands.submit_attempt(self.db, 'a', {'attemptId': 'q_att_reward', 'revision': 0, 'answers': {'q1': 'B'}}, run_tx)
        # Before quest completion marks questPassed=True, review is blocked
        with self.assertRaises(commands.StudentCommandError) as denied:
            commands.review_attempt(self.db, 'a', {'attemptId': 'q_att_reward'})
        self.assertEqual(denied.exception.status_code, 403)
        completed = quest.complete_quest_node(self.db, 'a', {'attemptId': 'q_att_reward', 'requestId': 'q_comp_reward'}, run_tx)
        self.assertTrue(completed['passed'])
        self.assertEqual(completed['awardedCoins'], 100)
        self.assertEqual(self.db.rows['ielts_students/a']['profile']['coins'], 150)
        self.assertIn('Danh hiệu: Cao Thủ Reading', self.db.rows['ielts_students/a']['profile']['inventory']['permanents'])
        self.assertNotIn('Danh hiệu: Bị Thu Hồi', self.db.rows['ielts_students/a']['profile']['inventory']['permanents'])
        self.assertEqual(self.db.rows['ielts_students/a']['profile']['inventory']['consumables']['1 Hộp Milo'], 2)
        # After passing Quest node, Review unlocks for the quest subset
        review = commands.review_attempt(self.db, 'a', {'attemptId': 'q_att_reward'})
        self.assertEqual(review['correctAnswers'], {'q1': 'B'})


if __name__ == '__main__': unittest.main()
