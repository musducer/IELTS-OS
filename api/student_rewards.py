"""Narrow UID-scoped reward & profile commands; only the Admin API may call these writes.

Catalog and mechanism amounts come from the server-owned per-UID projection.
Each mutation and its receipt commit in one Firestore transaction.
"""
from copy import deepcopy
from datetime import datetime, timedelta, timezone
import hashlib
import json
import secrets
import time

try:
    from api.student_commands import StudentCommandError as RewardCommandError
    from api.student_commands import _identity, _identifier, _read, _root
except ImportError:  # Vercel can load api/ modules directly from its function path.
    from student_commands import StudentCommandError as RewardCommandError
    from student_commands import _identity, _identifier, _read, _root


VN_TZ = timezone(timedelta(hours=7))


def _receipt(database, uid, request_id):
    return database.document(f'ielts_students/{uid}/rewardReceipts/{request_id}')


def _digest(action, values):
    raw = json.dumps({'action': action, 'values': values}, sort_keys=True, separators=(',', ':'))
    return hashlib.sha256(raw.encode()).hexdigest()


def _profile(row):
    value = deepcopy(row['profile'])
    balance = value.get('coins', 0)
    if type(balance) is not int or balance < 0:
        raise RewardCommandError(409, 'Reward balance is invalid')
    inventory = value.get('inventory') or {}
    if not isinstance(inventory, dict) or not isinstance(inventory.get('consumables', {}), dict) or not isinstance(inventory.get('permanents', []), list):
        raise RewardCommandError(409, 'Inventory is invalid')
    value['inventory'] = inventory
    return value


def _catalog_item(row, item_id=None, kind=None, item_name=None):
    catalog = row.get('giftCatalog')
    if not isinstance(catalog, list):
        raise RewardCommandError(409, 'Reward catalog is unavailable')
    matches = []
    if item_id:
        matches = [item for item in catalog if isinstance(item, dict) and item.get('id') == item_id]
    elif item_name:
        matches = [item for item in catalog if isinstance(item, dict) and str(item.get('name') or '').strip() == item_name]
    if len(matches) != 1 or matches[0].get('enabled') is not True:
        raise RewardCommandError(403, 'Reward is unavailable')
    item = matches[0]
    if kind and item.get('kind') != kind:
        raise RewardCommandError(403, 'Reward is unavailable')
    if item.get('kind') not in ('consumable', 'permanent') or not isinstance(item.get('name'), str) or not item['name']:
        raise RewardCommandError(409, 'Reward catalog is invalid')
    return item


def _mechanism(row, event, *, optional=False):
    mechanisms = row.get('rewardMechanisms')
    if not isinstance(mechanisms, list):
        if optional:
            return 0
        raise RewardCommandError(409, 'Reward policy is unavailable')
    matches = [item for item in mechanisms if isinstance(item, dict) and item.get('event') == event]
    if len(matches) != 1 or matches[0].get('enabled') is not True:
        if optional:
            return 0
        raise RewardCommandError(403, 'Reward is unavailable')
    amount = matches[0].get('coins')
    if type(amount) is not int or not 0 < amount <= 10000:
        if optional:
            return 0
        raise RewardCommandError(409, 'Reward policy is invalid')
    return amount


_MIRRORED_STUDENT_FIELDS = (
    'coins', 'inventory', 'currentStreak', 'lastLoginDate', 'lastDailyClaimDay',
    'pendingNotifications', 'debtMessage', 'errorDna', 'currentSessionId',
    'sessionClaimedAt', 'activeExamId', 'vocabGameDaily',
)


def _execute(database, uid, payload, action, values, run_transaction, mutate, *, mirror_workspace=True):
    uid = _identity(uid)
    request_id = _identifier(payload, 'requestId')
    fingerprint = _digest(action, values)

    def command(transaction):
        root_ref, row = _root(database, uid, transaction)
        receipt_ref = _receipt(database, uid, request_id)
        existing = _read(receipt_ref, transaction)
        if existing is not None:
            if existing.get('ownerUid') != uid or existing.get('fingerprint') != fingerprint:
                raise RewardCommandError(409, 'Request ID is already in use')
            return deepcopy(existing['response'])
        ws_ref = database.document('ielts_workspace/trung_linh_data') if mirror_workspace else None
        ws = _read(ws_ref, transaction) if ws_ref is not None else None
        profile = _profile(row)
        ws_extra = {}
        row_with_ws = {**row, '_ws_doc': ws, '_ws_extra': ws_extra}
        response = mutate(transaction, row_with_ws, profile)
        transaction.update(root_ref, {'profile': profile})
        transaction.set(receipt_ref, {'ownerUid': uid, 'fingerprint': fingerprint,
                                      'response': deepcopy(response), 'createdAt': int(time.time() * 1000)})
        if ws_ref is not None and isinstance(ws, dict):
            ws_update = dict(ws_extra)
            if isinstance(ws.get('students'), list):
                sid = str(profile.get('id') or '')
                updated_students = []
                changed = False
                for s in ws['students']:
                    if isinstance(s, dict) and str(s.get('id') or '') == sid:
                        merged = dict(s)
                        for key in _MIRRORED_STUDENT_FIELDS:
                            if key in profile:
                                merged[key] = deepcopy(profile[key])
                            elif key in merged:
                                merged.pop(key, None)
                        updated_students.append(merged)
                        changed = True
                    else:
                        updated_students.append(s)
                if changed:
                    ws_update['students'] = updated_students
            if ws_update:
                transaction.update(ws_ref, ws_update)
        return response

    return run_transaction(database, command)


def _is_consecutive_day(previous_iso, previous_vn_dmy, current_date):
    if isinstance(previous_iso, str) and len(previous_iso) == 10:
        try:
            prev = datetime.fromisoformat(previous_iso).date()
            return (current_date - prev).days == 1
        except ValueError:
            pass
    if isinstance(previous_vn_dmy, str) and '/' in previous_vn_dmy:
        parts = previous_vn_dmy.split('/')
        if len(parts) == 3 and all(p.isdigit() for p in parts):
            try:
                prev = datetime(int(parts[2]), int(parts[1]), int(parts[0])).date()
                return (current_date - prev).days == 1
            except ValueError:
                pass
    return False


def claim_daily(database, verified_uid, payload, run_transaction, *, now_ms=None):
    uid = _identity(verified_uid)
    # now_ms is for trusted server/test injection only; never source it from payload.
    now_ms = int(time.time() * 1000) if now_ms is None else int(now_ms)
    current_date = datetime.fromtimestamp(now_ms / 1000, VN_TZ).date()
    day = current_date.isoformat()
    vn_dmy = f'{current_date.day}/{current_date.month}/{current_date.year}'

    def mutate(_tx, row, profile):
        if profile.get('lastDailyClaimDay') == day or profile.get('lastLoginDate') == vn_dmy:
            raise RewardCommandError(409, 'Daily reward already claimed')
        daily_amount = _mechanism(row, 'DAILY_ATTENDANCE')
        consecutive = _is_consecutive_day(profile.get('lastDailyClaimDay'), profile.get('lastLoginDate'), current_date)
        prior_streak = int(profile.get('currentStreak') or 0) if isinstance(profile.get('currentStreak'), int) and profile.get('currentStreak') > 0 else 0
        new_streak = (prior_streak + 1) if consecutive else 1
        streak_bonus = _mechanism(row, 'WEEKLY_STREAK', optional=True) if (new_streak > 0 and new_streak % 7 == 0) else 0
        total_awarded = daily_amount + streak_bonus
        profile['coins'] += total_awarded
        profile['lastDailyClaimDay'] = day
        profile['lastLoginDate'] = vn_dmy
        profile['currentStreak'] = new_streak
        return {
            'day': day,
            'lastLoginDate': vn_dmy,
            'awardedCoins': total_awarded,
            'dailyCoins': daily_amount,
            'streakBonus': streak_bonus,
            'currentStreak': new_streak,
            'coins': profile['coins'],
        }

    return _execute(database, uid, payload, 'daily', {'day': day}, run_transaction, mutate)


def claim_review_reward(database, verified_uid, payload, run_transaction):
    result_id = _identifier(payload, 'resultId')

    def mutate(_tx, row, profile):
        results = row.get('results')
        if not isinstance(results, list):
            raise RewardCommandError(409, 'Results are unavailable')
        student_id = profile['id']
        result = next((r for r in results if isinstance(r, dict) and str(r.get('id') or '') == result_id and str(r.get('studentId') or '') == student_id), None)
        if not result or result.get('hiddenFromStudent') is True:
            raise RewardCommandError(404, 'Review result not found')
        if result.get('topicAssignmentId') and result.get('questPassed') is not True:
            raise RewardCommandError(403, 'Quest review is unavailable')
        inventory = profile['inventory']
        reviewed = list(inventory.get('reviewedQuizzes') or [])
        if result_id in reviewed:
            raise RewardCommandError(409, 'Review reward already claimed')
        amount = _mechanism(row, 'REVIEW_REWARD', optional=True)
        reviewed.append(result_id)
        inventory['reviewedQuizzes'] = reviewed
        profile['coins'] += amount
        return {'resultId': result_id, 'awardedCoins': amount, 'coins': profile['coins'], 'reviewedQuizzes': reviewed}

    return _execute(database, verified_uid, payload, 'review_reward', {'resultId': result_id}, run_transaction, mutate)


def acknowledge_notification(database, verified_uid, payload, run_transaction):
    notification_id = _identifier(payload, 'notificationId')

    def mutate(_tx, _row, profile):
        pending = profile.get('pendingNotifications', [])
        if not isinstance(pending, list):
            raise RewardCommandError(409, 'Notifications are invalid')
        matches = [item for item in pending if isinstance(item, dict) and str(item.get('id')) == notification_id]
        if len(matches) != 1:
            raise RewardCommandError(404, 'Notification not found')
        profile['pendingNotifications'] = [item for item in pending if item is not matches[0] and str(item.get('id')) != notification_id]
        return {'notificationId': notification_id, 'acknowledged': True}

    return _execute(database, verified_uid, payload, 'notification_ack',
                    {'notificationId': notification_id}, run_transaction, mutate, mirror_workspace=False)


def acknowledge_notifications_all(database, verified_uid, payload, run_transaction):
    def mutate(_tx, _row, profile):
        pending = profile.get('pendingNotifications', [])
        if not isinstance(pending, list):
            raise RewardCommandError(409, 'Notifications are invalid')
        cleared = len(pending)
        profile['pendingNotifications'] = []
        return {'acknowledgedAll': True, 'clearedCount': cleared}

    return _execute(database, verified_uid, payload, 'notification_ack_all', {}, run_transaction, mutate, mirror_workspace=False)


def purchase_reward(database, verified_uid, payload, run_transaction):
    item_id = _identifier(payload, 'itemId') if payload.get('itemId') else None
    item_name = str(payload.get('itemName') or '').strip() if (not item_id and isinstance(payload.get('itemName'), str)) else None
    if not item_id and not item_name:
        raise RewardCommandError(422, 'Invalid itemId')

    def mutate(_tx, row, profile):
        item = _catalog_item(row, item_id=item_id, item_name=item_name)
        price = item.get('price')
        if type(price) is not int or price < 1:
            raise RewardCommandError(403, 'Reward cannot be purchased')
        if profile['coins'] < price:
            raise RewardCommandError(409, 'Insufficient coins')
        name = item['name']
        inventory = profile['inventory']
        if item['kind'] == 'consumable':
            current = inventory.get('consumables', {}).get(name, 0)
            if type(current) is not int or current < 0:
                raise RewardCommandError(409, 'Inventory is invalid')
            inventory.setdefault('consumables', {})[name] = current + 1
        else:
            permanents = inventory.setdefault('permanents', [])
            if name in permanents or name in inventory.get('revokedPermanents', []):
                raise RewardCommandError(409, 'Reward is already owned or revoked')
            permanents.append(name)
        profile['coins'] -= price
        return {'itemId': item['id'], 'itemName': name, 'price': price, 'coins': profile['coins'],
                'inventory': deepcopy(inventory)}

    return _execute(database, verified_uid, payload, 'purchase', {'itemId': item_id or item_name}, run_transaction, mutate)


def spin_gacha(database, verified_uid, payload, run_transaction):
    def mutate(_tx, row, profile):
        cost = _mechanism(row, 'GACHA_SPIN_COST')
        duplicate_refund = _mechanism(row, 'GACHA_DUPLICATE_REFUND', optional=True)
        if profile['coins'] < cost:
            raise RewardCommandError(409, 'Insufficient coins')
        catalog = row.get('giftCatalog')
        if not isinstance(catalog, list):
            raise RewardCommandError(409, 'Reward catalog is unavailable')
        pool = []
        for item in catalog:
            if not isinstance(item, dict) or item.get('enabled') is not True:
                continue
            kind = item.get('kind')
            name = str(item.get('name') or '').strip()
            if kind in ('permanent', 'consumable') and name:
                pool.append({'type': kind.upper(), 'id': str(item.get('id') or ''), 'name': name})
        pool.append({'type': 'NONE', 'id': '', 'name': 'Chúc bạn may mắn lần sau'})
        pool.append({'type': 'NONE', 'id': '', 'name': 'Chúc bạn may mắn lần sau'})
        reward = secrets.choice(pool)
        inventory = profile['inventory']
        consumables = inventory.setdefault('consumables', {})
        permanents = inventory.setdefault('permanents', [])
        revoked = set(inventory.get('revokedPermanents') or [])
        refund = 0
        is_duplicate = False
        if reward['type'] == 'PERMANENT':
            if reward['name'] in permanents or reward['name'] in revoked:
                refund = duplicate_refund
                is_duplicate = True
            else:
                permanents.append(reward['name'])
        elif reward['type'] == 'CONSUMABLE':
            consumables[reward['name']] = int(consumables.get(reward['name']) or 0) + 1
        net_delta = refund - cost
        profile['coins'] += net_delta
        return {
            'outcomeType': reward['type'],
            'itemId': reward['id'],
            'itemName': reward['name'],
            'isDuplicate': is_duplicate,
            'cost': cost,
            'duplicateRefund': refund,
            'netCoins': net_delta,
            'coins': profile['coins'],
            'inventory': deepcopy(inventory),
        }

    return _execute(database, verified_uid, payload, 'gacha_spin', {}, run_transaction, mutate)


def _slot_from_name(name):
    if name.startswith('Danh hiệu:'):
        return 'titles', 'equippedTitle', name.removeprefix('Danh hiệu: ').strip()
    if name.startswith('Giao diện:'):
        return 'themes', 'equippedTheme', name
    if name.startswith('Khung avatar:'):
        return 'frames', 'equippedFrame', name
    if name.startswith('Linh thú:'):
        return 'pets', 'equippedPet', name
    return None, None, None


def equip_reward(database, verified_uid, payload, run_transaction):
    item_id = _identifier(payload, 'itemId') if payload.get('itemId') else None
    item_name = str(payload.get('itemName') or '').strip() if (not item_id and isinstance(payload.get('itemName'), str)) else None
    if not item_id and not item_name:
        raise RewardCommandError(422, 'Invalid itemId')

    def mutate(_tx, row, profile):
        inventory = profile['inventory']
        owned_permanents = inventory.get('permanents', [])
        revoked = set(inventory.get('revokedPermanents') or [])
        field = None
        equipped_value = None
        resolved_id = item_id or ''
        resolved_name = item_name or ''
        try:
            item = _catalog_item(row, item_id=item_id, kind='permanent', item_name=item_name)
            group = item.get('group')
            field = {'titles': 'equippedTitle', 'themes': 'equippedTheme',
                     'frames': 'equippedFrame', 'pets': 'equippedPet'}.get(group)
            resolved_id = item['id']
            resolved_name = item['name']
            if field:
                equipped_value = resolved_name.removeprefix('Danh hiệu: ') if group == 'titles' else resolved_name
        except RewardCommandError:
            if not item_name:
                raise
            _, field, equipped_value = _slot_from_name(item_name)
            resolved_name = item_name
        if field is None or not equipped_value:
            raise RewardCommandError(403, 'Reward cannot be equipped')
        if resolved_name not in owned_permanents or resolved_name in revoked:
            raise RewardCommandError(403, 'Reward is not owned')
        # Toggle behavior: clicking an already-equipped item unequips it.
        if inventory.get(field) == equipped_value:
            inventory.pop(field, None)
            new_equipped = None
        else:
            inventory[field] = equipped_value
            new_equipped = equipped_value
        return {'itemId': resolved_id, 'itemName': resolved_name, 'equipped': new_equipped, 'slot': field,
                'inventory': deepcopy(inventory)}

    return _execute(database, verified_uid, payload, 'equip', {'itemId': item_id or item_name}, run_transaction, mutate)


def use_reward(database, verified_uid, payload, run_transaction):
    uid = _identity(verified_uid)
    item_id = _identifier(payload, 'itemId') if payload.get('itemId') else None
    item_name = str(payload.get('itemName') or '').strip() if (not item_id and isinstance(payload.get('itemName'), str)) else None
    if not item_id and not item_name:
        raise RewardCommandError(422, 'Invalid itemId')

    def mutate(transaction, row, profile):
        consumables = profile['inventory'].setdefault('consumables', {})
        resolved_id = item_id or ''
        name = item_name or ''
        try:
            item = _catalog_item(row, item_id=item_id, kind='consumable', item_name=item_name)
            resolved_id = item['id']
            name = item['name']
        except RewardCommandError:
            if not item_name or item_name not in consumables:
                raise
        count = consumables.get(name, 0)
        if type(count) is not int or count < 1:
            raise RewardCommandError(403, 'Reward is not owned')
        if count == 1:
            consumables.pop(name)
        else:
            consumables[name] = count - 1
        code = f'OS-{secrets.token_hex(3).upper()}'
        now = int(time.time() * 1000)
        ledger_entry = {
            'code': code,
            'studentId': profile['id'],
            'studentName': str(profile.get('name') or ''),
            'ownerUid': uid,
            'item': name,
            'createdAt': now,
            'redeemed': False,
        }
        # Mirror reward code into teacher workspace ledger when present so teacher verification works seamlessly.
        ws = row.get('_ws_doc')
        if isinstance(ws, dict):
            existing_codes = ws.get('rewardCodes') if isinstance(ws.get('rewardCodes'), list) else []
            row['_ws_extra']['rewardCodes'] = [*existing_codes, ledger_entry]
        transaction.set(database.document(f'ielts_students/{uid}/rewardCodes/{code}'), ledger_entry)
        return {'itemId': resolved_id, 'itemName': name, 'remaining': count - 1, 'code': code,
                'inventory': deepcopy(profile['inventory'])}

    return _execute(database, uid, payload, 'use', {'itemId': item_id or item_name}, run_transaction, mutate)


def award_vocabulary(database, verified_uid, payload, run_transaction):
    uid = _identity(verified_uid)
    event_id = _identifier(payload, 'eventId')

    def mutate(transaction, row, profile):
        event_ref = database.document(f'ielts_students/{uid}/vocabEvents/{event_id}')
        event = _read(event_ref, transaction)
        if (not isinstance(event, dict) or event.get('ownerUid') != uid or
                event.get('kind') != 'review' or event.get('eligible') is not True or
                event.get('awarded') is True):
            raise RewardCommandError(403, 'Vocabulary award is unavailable')
        amount = _mechanism(row, 'VOCAB_REVIEW')
        profile['coins'] += amount
        transaction.update(event_ref, {'awarded': True})
        return {'eventId': event_id, 'awardedCoins': amount, 'coins': profile['coins']}

    return _execute(database, uid, payload, 'vocabulary', {'eventId': event_id}, run_transaction, mutate)


def award_vocab_game(database, verified_uid, payload, run_transaction, *, now_ms=None):
    uid = _identity(verified_uid)
    now_ms = int(time.time() * 1000) if now_ms is None else int(now_ms)
    day = datetime.fromtimestamp(now_ms / 1000, VN_TZ).date().isoformat()
    raw_coins = payload.get('correctCount', payload.get('awardedCoins', 0))
    if type(raw_coins) is not int or not 1 <= raw_coins <= 30:
        raise RewardCommandError(422, 'Invalid vocabulary game score')

    def mutate(_tx, _row, profile):
        rec = profile.get('vocabGameDaily')
        current_count = int(rec.get('count') or 0) if isinstance(rec, dict) and rec.get('date') == day else 0
        if current_count >= 3:
            raise RewardCommandError(409, 'Daily vocabulary game limit reached')
        profile['vocabGameDaily'] = {'date': day, 'count': current_count + 1}
        profile['coins'] += raw_coins
        return {'day': day, 'count': current_count + 1, 'awardedCoins': raw_coins, 'coins': profile['coins']}

    return _execute(database, uid, payload, 'vocab_game', {'day': day, 'coins': raw_coins}, run_transaction, mutate)


def acknowledge_debt(database, verified_uid, payload, run_transaction):
    def mutate(_tx, _row, profile):
        profile.pop('debtMessage', None)
        return {'acknowledged': True}

    return _execute(database, verified_uid, payload, 'ack_debt', {}, run_transaction, mutate, mirror_workspace=False)


def update_session_presence(database, verified_uid, payload, run_transaction):
    session_id = payload.get('currentSessionId')
    if session_id is not None and (not isinstance(session_id, str) or len(session_id) > 128):
        raise RewardCommandError(422, 'Invalid session ID')
    active_exam_id = payload.get('activeExamId')
    if active_exam_id is not None and (not isinstance(active_exam_id, str) or len(active_exam_id) > 128):
        raise RewardCommandError(422, 'Invalid active exam ID')

    def mutate(_tx, _row, profile):
        now = int(time.time() * 1000)
        if session_id is not None:
            profile['currentSessionId'] = session_id
            profile['sessionClaimedAt'] = now
        if 'activeExamId' in payload:
            if active_exam_id:
                profile['activeExamId'] = active_exam_id
            else:
                profile.pop('activeExamId', None)
        return {'currentSessionId': profile.get('currentSessionId'), 'activeExamId': profile.get('activeExamId'),
                'sessionClaimedAt': profile.get('sessionClaimedAt')}

    return _execute(database, verified_uid, payload, 'session_presence',
                    {'sessionId': session_id, 'activeExamId': active_exam_id}, run_transaction, mutate, mirror_workspace=False)


_ALLOWED_DNA_KEYS = {
    'signature', 'updatedAt', 'totalAnalyzedAttempts', 'totalQuestionsAnalyzed',
    'typeAccuracy', 'categoryBreakdown', 'recurringTraps', 'actionPlanVi', 'actionPlanEn',
}


def save_error_dna(database, verified_uid, payload, run_transaction):
    raw_dna = payload.get('errorDna')
    if not isinstance(raw_dna, dict) or not raw_dna.get('signature'):
        raise RewardCommandError(422, 'Invalid errorDna payload')
    sanitized = {k: deepcopy(v) for k, v in raw_dna.items() if k in _ALLOWED_DNA_KEYS}
    if len(json.dumps(sanitized, ensure_ascii=False)) > 32768:
        raise RewardCommandError(422, 'errorDna payload too large')

    def mutate(_tx, _row, profile):
        profile['errorDna'] = sanitized
        return {'saved': True, 'signature': str(sanitized.get('signature') or '')}

    return _execute(database, verified_uid, payload, 'save_error_dna',
                    {'signature': str(sanitized.get('signature') or '')}, run_transaction, mutate, mirror_workspace=False)
