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

    def test_daily_seven_day_streak_and_equip_toggle_and_use_code_ledger(self):
        self.db.rows['ielts_workspace/trung_linh_data'] = {'rewardCodes': []}
        self.db.rows['ielts_students/a']['rewardMechanisms'].extend([
            {'event': 'WEEKLY_STREAK', 'coins': 300, 'enabled': True},
            {'event': 'GACHA_SPIN_COST', 'coins': 50, 'enabled': True},
            {'event': 'GACHA_DUPLICATE_REFUND', 'coins': 20, 'enabled': True},
            {'event': 'REVIEW_REWARD', 'coins': 25, 'enabled': True},
        ])
        self.db.rows['ielts_students/a']['profile'].update({
            'currentStreak': 6,
            'lastDailyClaimDay': '2023-11-14',
            'debtMessage': 'Please pay tuition',
        })
        # 2023-11-15 in UTC+7
        day7 = rewards.claim_daily(self.db, 'a', {'requestId': 'daily_7'}, run_tx, now_ms=1700020000000)
        self.assertEqual((day7['currentStreak'], day7['streakBonus'], day7['awardedCoins']), (7, 300, 320))
        self.assertEqual(self.db.rows['ielts_students/a']['profile']['coins'], 420)
        # Equip then toggle unequip
        eq1 = rewards.equip_reward(self.db, 'a', {'requestId': 'eq_1', 'itemId': 'gold'}, run_tx)
        self.assertEqual(eq1['equipped'], 'Giao diện: Hoàng Kim')
        eq2 = rewards.equip_reward(self.db, 'a', {'requestId': 'eq_2', 'itemId': 'gold'}, run_tx)
        self.assertIsNone(eq2['equipped'])
        # Use consumable returns server code and records ledger entry
        rewards.purchase_reward(self.db, 'a', {'requestId': 'buy_milo', 'itemId': 'milo'}, run_tx)
        used = rewards.use_reward(self.db, 'a', {'requestId': 'use_milo', 'itemId': 'milo'}, run_tx)
        self.assertTrue(used['code'].startswith('OS-'))
        self.assertEqual(self.db.rows['ielts_workspace/trung_linh_data']['rewardCodes'][0]['code'], used['code'])
        # Gacha deducts cost & uses server RNG
        gacha = rewards.spin_gacha(self.db, 'a', {'requestId': 'gacha_1'}, run_tx)
        self.assertIn(gacha['outcomeType'], ('PERMANENT', 'CONSUMABLE', 'NONE'))
        self.assertEqual(rewards.spin_gacha(self.db, 'a', {'requestId': 'gacha_1'}, run_tx), gacha)
        # Review reward once per submitted result
        self.db.rows['ielts_students/a']['results'] = [{'id': 'res_1', 'studentId': 'student-a'}]
        rev = rewards.claim_review_reward(self.db, 'a', {'requestId': 'rev_1', 'resultId': 'res_1'}, run_tx)
        self.assertEqual(rev['awardedCoins'], 25)
        with self.assertRaises(rewards.RewardCommandError):
            rewards.claim_review_reward(self.db, 'a', {'requestId': 'rev_2', 'resultId': 'res_1'}, run_tx)
        # Vocab game daily cap of 3
        for idx in range(3):
            rewards.award_vocab_game(self.db, 'a', {'requestId': f'vg_{idx}', 'correctCount': 10}, run_tx, now_ms=1700020000000)
        with self.assertRaises(rewards.RewardCommandError):
            rewards.award_vocab_game(self.db, 'a', {'requestId': 'vg_4', 'correctCount': 10}, run_tx, now_ms=1700020000000)
        # Debt ack, notifications ack-all, session presence, error DNA
        rewards.acknowledge_debt(self.db, 'a', {'requestId': 'debt_1'}, run_tx)
        self.assertNotIn('debtMessage', self.db.rows['ielts_students/a']['profile'])
        rewards.acknowledge_notifications_all(self.db, 'a', {'requestId': 'nack_all_1'}, run_tx)
        self.assertEqual(self.db.rows['ielts_students/a']['profile']['pendingNotifications'], [])
        rewards.update_session_presence(self.db, 'a', {'requestId': 'sess_1', 'currentSessionId': 'dev-1', 'activeExamId': 'exam1'}, run_tx)
        self.assertEqual(self.db.rows['ielts_students/a']['profile']['activeExamId'], 'exam1')
        rewards.save_error_dna(self.db, 'a', {'requestId': 'dna_1', 'errorDna': {'signature': 'v2_abc', 'coins': 999999}}, run_tx)
        self.assertEqual(self.db.rows['ielts_students/a']['profile']['errorDna'], {'signature': 'v2_abc'})


if __name__ == '__main__': unittest.main()
