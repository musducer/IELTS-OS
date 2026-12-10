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
    def setUp(self):
        self.db = DB()
        for index in range(8):
            self.db.rows[f'ielts_students/a/cards/word_{index}'] = {
                'ownerUid': 'a', 'id': f'word_{index}', 'word': f'word{index}',
                'meaning': f'meaning{index}', 'deleted': False,
            }

    def play_game(self, suffix, at=1700020000000):
        started = rewards.award_vocab_game(self.db, 'a', {
            'action': 'start', 'requestId': f'game_{suffix}',
            'cardIds': [f'word_{i}' for i in range(8)],
        }, run_tx, now_ms=at)
        self.assertEqual(len(started['challenges']), 30)
        private = self.db.rows[f"ielts_students/a/vocabGameRuns/{started['runId']}"]['challenges']
        transcript = [{'challengeId': item['id'], 'token': item['answerToken']} for item in private[:4]]
        return rewards.award_vocab_game(self.db, 'a', {
            'action': 'bank', 'requestId': f'game_{suffix}_bank', 'runId': started['runId'],
            'transcript': transcript,
        }, run_tx, now_ms=at + 3000)

    def test_vocab_game_rejects_client_score_without_server_run(self):
        with self.assertRaises(rewards.RewardCommandError):
            rewards.award_vocab_game(self.db, 'a', {
                'requestId': 'forged_1', 'correctCount': 30,
            }, run_tx, now_ms=1700020000000)
        self.assertEqual(self.db.rows['ielts_students/a']['profile']['coins'], 100)

    def test_vocab_game_server_challenge_steps_and_bank_are_idempotent(self):
        at = 1700020000000
        payload = {'action': 'start', 'requestId': 'game_secure',
                   'cardIds': [f'word_{i}' for i in range(8)]}
        started = rewards.award_vocab_game(self.db, 'a', payload, run_tx, now_ms=at)
        self.assertEqual(rewards.award_vocab_game(self.db, 'a', payload, run_tx, now_ms=at), started)
        public_json = __import__('json').dumps(started)
        self.assertNotIn('answerToken', public_json)
        self.assertNotIn('cardId', public_json)
        self.assertNotIn('word_0', public_json)
        private = self.db.rows[f"ielts_students/a/vocabGameRuns/{started['runId']}"]['challenges']
        transcript = [{'challengeId': item['id'], 'token': item['answerToken']} for item in private[:4]]
        with self.assertRaises(rewards.RewardCommandError):
            rewards.award_vocab_game(self.db, 'a', {
                'action': 'bank', 'requestId': 'bank_early', 'runId': started['runId'],
                'transcript': transcript,
            }, run_tx, now_ms=at + 100)
        with self.assertRaises(rewards.RewardCommandError):
            rewards.award_vocab_game(self.db, 'a', {
                'action': 'bank', 'requestId': 'bank_wrong', 'runId': started['runId'],
                'transcript': [{'challengeId': private[0]['id'], 'token': 'forged'}],
            }, run_tx, now_ms=at + 3000)
        bank = {'action': 'bank', 'requestId': 'bank_secure', 'runId': started['runId'],
                'transcript': transcript}
        paid = rewards.award_vocab_game(self.db, 'a', bank, run_tx, now_ms=at + 3000)
        self.assertEqual(paid['awardedCoins'], 12)
        self.assertEqual(self.db.rows['ielts_students/a']['profile']['coins'], 112)
        self.assertEqual(rewards.award_vocab_game(self.db, 'a', bank, run_tx, now_ms=at + 3000), paid)
        with self.assertRaises(rewards.RewardCommandError):
            rewards.award_vocab_game(self.db, 'a', {**bank, 'requestId': 'bank_again'}, run_tx, now_ms=at + 2100)

    def test_vocab_game_rejects_out_of_order_foreign_and_spoofed_scores(self):
        at = 1700020000000
        started = rewards.award_vocab_game(self.db, 'a', {
            'action': 'start', 'requestId': 'game_order', 'cardIds': [f'word_{i}' for i in range(8)],
        }, run_tx, now_ms=at)
        private = self.db.rows[f"ielts_students/a/vocabGameRuns/{started['runId']}"]['challenges']
        valid = [{'challengeId': item['id'], 'token': item['answerToken']} for item in private[:4]]
        for bad in (list(reversed(valid)), [{**valid[0], 'token': 'f' * 16}, *valid[1:]]):
            with self.assertRaises(rewards.RewardCommandError):
                rewards.award_vocab_game(self.db, 'a', {
                    'action': 'bank', 'requestId': f'bad_{len(self.db.reads)}',
                    'runId': started['runId'], 'transcript': bad,
                }, run_tx, now_ms=at + 3000)
        with self.assertRaises(rewards.RewardCommandError):
            rewards.award_vocab_game(self.db, 'a', {
                'action': 'bank', 'requestId': 'spoofed_count',
                'runId': started['runId'], 'transcript': valid, 'correctCount': 30,
            }, run_tx, now_ms=at + 3000)
        with self.assertRaises(rewards.RewardCommandError):
            rewards.award_vocab_game(self.db, 'b', {
                'action': 'bank', 'requestId': 'foreign_bank', 'runId': started['runId'],
                'transcript': valid,
            }, run_tx, now_ms=at + 3000)
        self.assertEqual(self.db.rows['ielts_students/a']['profile']['coins'], 100)

    def test_vocab_game_start_is_bounded_and_legacy_uid_path_cards_work(self):
        at = 1700020000000
        del self.db.rows['ielts_students/a/cards/word_0']['ownerUid']
        for index in range(12):
            payload = {'action': 'start', 'requestId': f'bounded_{index}',
                       'cardIds': [f'word_{i}' for i in range(8)]}
            first = rewards.award_vocab_game(self.db, 'a', payload, run_tx, now_ms=at)
            self.assertEqual(len(first['challenges']), 30)
            self.assertEqual(rewards.award_vocab_game(self.db, 'a', payload, run_tx, now_ms=at), first)
        self.assertEqual(self.db.rows['ielts_students/a']['profile']['vocabGameStartsDaily']['count'], 12)
        with self.assertRaises(rewards.RewardCommandError):
            rewards.award_vocab_game(self.db, 'a', {
                'action': 'start', 'requestId': 'bounded_12',
                'cardIds': [f'word_{i}' for i in range(8)],
            }, run_tx, now_ms=at)

    def test_vocab_game_offline_bank_keeps_original_reward_day(self):
        at = 1700020000000
        started = rewards.award_vocab_game(self.db, 'a', {
            'action': 'start', 'requestId': 'offline_start',
            'cardIds': [f'word_{i}' for i in range(8)],
        }, run_tx, now_ms=at)
        private = self.db.rows[f"ielts_students/a/vocabGameRuns/{started['runId']}"]['challenges']
        transcript = [{'challengeId': item['id'], 'token': item['answerToken']} for item in private[:4]]
        bank = {'action': 'bank', 'requestId': 'offline_start_bank',
                'runId': started['runId'], 'transcript': transcript}
        replay_at = at + 60 * 24 * 60 * 60 * 1000
        paid = rewards.award_vocab_game(self.db, 'a', bank, run_tx, now_ms=replay_at)
        self.assertEqual(paid['rewardDay'], self.db.rows['ielts_students/a/vocabGameRuns/offline_start']['rewardDay'])
        self.assertNotEqual(paid['day'], paid['rewardDay'])
        self.assertEqual(paid['count'], 0)
        self.assertEqual(paid['awardedCoins'], 12)
        self.assertEqual(rewards.award_vocab_game(self.db, 'a', bank, run_tx, now_ms=replay_at), paid)
        self.assertEqual(self.db.rows['ielts_students/a']['profile']['coins'], 112)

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
        # Vocab game daily cap of 3 server-verified runs.
        for idx in range(3):
            self.play_game(f'cap_{idx}', at=1700020000000 + idx * 10000)
        with self.assertRaises(rewards.RewardCommandError):
            self.play_game('cap_4', at=1700020000000 + 40000)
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
