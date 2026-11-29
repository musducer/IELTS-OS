import asyncio
import unittest
from unittest.mock import MagicMock, patch
from fastapi import BackgroundTasks, HTTPException
from api import index


class GenerationBillingTests(unittest.TestCase):
    def advance(self, claim, reserve_error=None):
        store = MagicMock()
        batch = {'batch_id': 'synthetic_batch_123', 'results': []}
        store.load_batch.return_value = batch
        store.claim_next_file.return_value = claim
        tasks = BackgroundTasks()
        with patch.object(index, '_require_exam_manager', return_value={'uid': 'teacher-a', 'email': 'teacher@example.test'}), \
             patch.object(index, '_firebase_exam_generation_store', return_value=store), \
             patch.object(index, '_public_exam_batch', return_value=batch), \
             patch.object(index, '_reserve_generation_budget', side_effect=reserve_error) as reserve:
            try:
                result = asyncio.run(index.advance_exam_generation_batch('synthetic_batch_123', None, tasks))
            except HTTPException as error:
                result = error
        return result, store, tasks, reserve

    def test_no_work_does_not_reserve_units(self):
        result, store, tasks, reserve = self.advance(None)
        self.assertFalse(result['claimed']); reserve.assert_not_called(); self.assertEqual(len(tasks.tasks), 0)

    def test_work_reserved_before_starting_worker(self):
        claim = {'row_id': 'row-a', 'row': {'billing_generation': 0}}
        result, store, tasks, reserve = self.advance(claim)
        self.assertTrue(result['claimed']); reserve.assert_called_once(); self.assertEqual(len(tasks.tasks), 1)

    def test_exhausted_budget_releases_lease_and_preserves_checkpoint(self):
        claim = {'row_id': 'row-a', 'row': {'billing_generation': 0, 'checkpoint_blob': 'synthetic'}}
        result, store, tasks, reserve = self.advance(claim, HTTPException(status_code=429, detail='quota'))
        self.assertEqual(result.status_code, 429); self.assertEqual(len(tasks.tasks), 0)
        update = store.complete_file.call_args.args[-1]
        self.assertEqual(update['status'], 'QUEUED')
        self.assertNotIn('checkpoint_blob', update)
        self.assertNotIn('job_id', update)
