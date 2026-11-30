import copy
import unittest
from api import student_rewards as rewards


class Snapshot:
    def __init__(self, value):
        self.value = copy.deepcopy(value)
        self.exists = value is not None
    def to_dict(self): return copy.deepcopy(self.value)


class Ref:
    def __init__(self, db, path): self.db, self.path = db, path
    def get(self, transaction=None):
        self.db.reads.append(self.path)
        return Snapshot(self.db.rows.get(self.path))


class Tx:
    def __init__(self, db): self.db = db
    def set(self, ref, value): self.db.rows[ref.path] = copy.deepcopy(value)
    def update(self, ref, value): self.db.rows[ref.path].update(copy.deepcopy(value))


class DB:
    def __init__(self):
        self.reads = []
        self.rows = {'ielts_students/a': {
            'schemaVersion': 1, 'ownerUid': 'a', 'profile': {'id': 'student-a', 'coins': 100,
                'inventory': {'consumables': {}, 'permanents': ['Giao diện: Hoàng Kim']},
                'pendingNotifications': [{'id': 'notice-1', 'title': 'Hi'}]},
            'giftCatalog': [{'id': 'milo', 'name': '1 Hộp Milo', 'kind': 'consumable', 'price': 40, 'enabled': True},
                            {'id': 'gold', 'name': 'Giao diện: Hoàng Kim', 'kind': 'permanent', 'group': 'themes', 'price': 0, 'enabled': True}],
            'rewardMechanisms': [{'event': 'DAILY_ATTENDANCE', 'coins': 20, 'enabled': True},
                                 {'event': 'VOCAB_REVIEW', 'coins': 5, 'enabled': True}],
        }, 'ielts_students/b': {'schemaVersion': 1, 'ownerUid': 'b', 'profile': {'id': 'student-b', 'coins': 20}}}
    def document(self, path): return Ref(self, path)


def run_tx(db, callback): return callback(Tx(db))


class RewardTests(unittest.TestCase):
    def setUp(self): self.db = DB()

    def test_daily_claim_once_per_server_day_and_uid(self):
        payload = {'requestId': 'daily_request_123', 'coins': 99999, 'studentId': 'student-b'}
        first = rewards.claim_daily(self.db, 'a', payload, run_tx, now_ms=1700000000000)
        self.assertEqual(rewards.claim_daily(self.db, 'a', payload, run_tx, now_ms=1700000000000), first)
        self.assertEqual(self.db.rows['ielts_students/a']['profile']['coins'], 120)
        self.assertEqual(self.db.rows['ielts_students/b']['profile']['coins'], 20)
        with self.assertRaises(rewards.RewardCommandError):
            rewards.claim_daily(self.db, 'a', {'requestId': 'daily_request_456'}, run_tx, now_ms=1700000000000)
        self.assertTrue(all('/b' not in path for path in self.db.reads))

    def test_purchase_uses_catalog_price_and_replay_is_safe(self):
        payload = {'requestId': 'purchase_request_123', 'itemId': 'milo', 'price': 0, 'coinDelta': 1000}
        first = rewards.purchase_reward(self.db, 'a', payload, run_tx)
        self.assertEqual(rewards.purchase_reward(self.db, 'a', payload, run_tx), first)
        profile = self.db.rows['ielts_students/a']['profile']
        self.assertEqual(profile['coins'], 60)
        self.assertEqual(profile['inventory']['consumables']['1 Hộp Milo'], 1)
        with self.assertRaises(rewards.RewardCommandError):
            rewards.purchase_reward(self.db, 'a', {'requestId': 'purchase_request_123', 'itemId': 'gold'}, run_tx)

    def test_acknowledge_equip_use_check_owned_state(self):
        rewards.acknowledge_notification(self.db, 'a', {'requestId': 'ack_request_123', 'notificationId': 'notice-1'}, run_tx)
        self.assertEqual(self.db.rows['ielts_students/a']['profile']['pendingNotifications'], [])
        rewards.equip_reward(self.db, 'a', {'requestId': 'equip_request_123', 'itemId': 'gold'}, run_tx)
        self.assertEqual(self.db.rows['ielts_students/a']['profile']['inventory']['equippedTheme'], 'Giao diện: Hoàng Kim')
        rewards.purchase_reward(self.db, 'a', {'requestId': 'purchase_request_123', 'itemId': 'milo'}, run_tx)
        rewards.use_reward(self.db, 'a', {'requestId': 'use_request_123', 'itemId': 'milo'}, run_tx)
        self.assertEqual(self.db.rows['ielts_students/a']['profile']['inventory']['consumables'].get('1 Hộp Milo', 0), 0)

    def test_vocabulary_award_requires_server_owned_event(self):
        payload = {'requestId': 'vocab_request_123', 'eventId': 'review_123', 'coins': 9999}
        with self.assertRaises(rewards.RewardCommandError):
            rewards.award_vocabulary(self.db, 'a', payload, run_tx)
        self.db.rows['ielts_students/a/vocabEvents/review_123'] = {'ownerUid': 'a', 'kind': 'review', 'eligible': True}
        first = rewards.award_vocabulary(self.db, 'a', payload, run_tx)
        self.assertEqual(rewards.award_vocabulary(self.db, 'a', payload, run_tx), first)
        self.assertEqual(self.db.rows['ielts_students/a']['profile']['coins'], 105)


if __name__ == '__main__': unittest.main()
