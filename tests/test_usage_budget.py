import unittest
from api.usage_budget import reserve_daily_units, BudgetExceeded, request_units


class Snapshot:
    def __init__(self, value): self.value = value; self.exists = value is not None
    def to_dict(self): return self.value


class Reference:
    def __init__(self, db, name): self.db = db; self.name = name
    def get(self, transaction=None): return Snapshot(self.db.values.get(self.name))


class Database:
    def __init__(self): self.values = {}
    def collection(self, _name): return self
    def document(self, name): return Reference(self, name)


class Transaction:
    def __init__(self, db): self.db = db; self.writes = []
    def set(self, ref, data): self.writes.append((ref.name, data))


def run(db, fn):
    tx = Transaction(db)
    fn(tx)
    db.values.update(tx.writes)


class DurableBudgetTests(unittest.TestCase):
    def test_budget_survives_new_worker_and_rejects_without_partial_write(self):
        db = Database()
        reserve_daily_units(db, run, 'a', 2, user_limit=3)
        before = dict(db.values)
        with self.assertRaises(BudgetExceeded): reserve_daily_units(db, run, 'a', 2, user_limit=3)
        self.assertEqual(before, db.values)

    def test_global_cap_spans_users_and_resets_only_by_day(self):
        db = Database()
        reserve_daily_units(db, run, 'a', 2, global_limit=3, day='2026-11-27')
        with self.assertRaises(BudgetExceeded): reserve_daily_units(db, run, 'b', 2, global_limit=3, day='2026-11-27')
        reserve_daily_units(db, run, 'b', 2, global_limit=3, day='2026-11-28')

    def test_cost_classes(self):
        self.assertEqual(request_units('/api/exam-generation/batches/x/advance'), 0)
        self.assertEqual(request_units('/api/ai_explain'), 1)
        self.assertEqual(request_units('/api/health'), 0)
        self.assertEqual(request_units('/api/ai_nonexistent'), 0)

    def test_replayed_claim_is_only_billed_once(self):
        db = Database()
        reserve_daily_units(db, run, 'a', 25, reservation_id='batch:row:generation:0')
        before = dict(db.values)
        reserve_daily_units(db, run, 'a', 25, reservation_id='batch:row:generation:0')
        self.assertEqual(db.values, before)
        reserve_daily_units(db, run, 'a', 25, reservation_id='batch:row:generation:1')
        self.assertEqual(sum(v.get('units', 0) for k,v in db.values.items() if k.endswith('_global')), 50)

    def test_workflow_reservation_survives_day_and_manager_change(self):
        db = Database()
        reserve_daily_units(db, run, 'a', 25, reservation_id='batch:row:0', day='2026-11-27')
        before = dict(db.values)
        reserve_daily_units(db, run, 'b', 25, reservation_id='batch:row:0', day='2026-11-28')
        self.assertEqual(db.values, before)
