"""Durable request-unit budgets, shared across instances. No PII or prompts stored."""
import datetime
import hashlib


class BudgetExceeded(Exception):
    pass


def request_units(path):
    # Exact route registration keeps unsupported URLs from consuming shared quota.
    return {
        '/api/scan_exam_page': 10, '/api/ai_transcribe': 10,
        '/api/ai_critique': 5, '/api/writing/critique': 5, '/api/writing_critique': 5,
        '/api/ai_feedback': 5, '/api/writing_sandbox_coach': 5,
        '/api/ai_explain': 1, '/api/analyze_error_dna': 1,
        '/api/review_copilot': 1, '/api/ai_review_chat': 1, '/api/ai_vocab': 1,
    }.get(path, 0)


def reserve_daily_units(database, run_transaction, uid, units, *, user_limit=500, global_limit=20000, day=None, reservation_id=None):
    if not uid or units < 0:
        raise ValueError('Invalid usage reservation')
    if units == 0:
        return
    day = day or datetime.datetime.now(datetime.timezone.utc).date().isoformat()
    uid_hash = hashlib.sha256(uid.encode()).hexdigest()
    counters = database.collection('ielts_usage_budgets')
    user_ref = counters.document(f'{day}_user_{uid_hash}')
    global_ref = counters.document(f'{day}_global')
    receipt_ref = counters.document('receipt_' + hashlib.sha256(str(reservation_id).encode()).hexdigest()) if reservation_id else None

    def reserve(transaction):
        if receipt_ref is not None and receipt_ref.get(transaction=transaction).exists:
            return  # Replays/lease resumes for the same workflow have already reserved units.
        # Read every document before the first write, as required by Firestore.
        user_snap = user_ref.get(transaction=transaction)
        global_snap = global_ref.get(transaction=transaction)
        user_used = int((user_snap.to_dict() or {}).get('units', 0)) if user_snap.exists else 0
        global_used = int((global_snap.to_dict() or {}).get('units', 0)) if global_snap.exists else 0
        if user_used + units > user_limit or global_used + units > global_limit:
            raise BudgetExceeded('Daily AI request budget reached')
        transaction.set(user_ref, {'day': day, 'units': user_used + units})
        transaction.set(global_ref, {'day': day, 'units': global_used + units})
        if receipt_ref is not None:
            transaction.set(receipt_ref, {'day': day, 'reservedUnits': units})

    run_transaction(database, reserve)
