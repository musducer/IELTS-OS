"""Narrow UID-scoped reward commands; only the Admin API may call these writes.

Catalog and mechanism amounts come from the server-owned per-UID projection.
Each mutation and its receipt commit in one Firestore transaction.
"""
from copy import deepcopy
from datetime import datetime, timedelta, timezone
import hashlib
import json
import time

try:
    from api.student_commands import StudentCommandError as RewardCommandError
    from api.student_commands import _identity, _identifier, _read, _root
except ImportError:  # Vercel can load api/ modules directly from its function path.
    from student_commands import StudentCommandError as RewardCommandError
    from student_commands import _identity, _identifier, _read, _root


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


def _catalog_item(row, item_id, kind=None):
    catalog = row.get('giftCatalog')
    if not isinstance(catalog, list):
        raise RewardCommandError(409, 'Reward catalog is unavailable')
    matches = [item for item in catalog if isinstance(item, dict) and item.get('id') == item_id]
    if len(matches) != 1 or matches[0].get('enabled') is not True:
        raise RewardCommandError(403, 'Reward is unavailable')
    item = matches[0]
    if kind and item.get('kind') != kind:
        raise RewardCommandError(403, 'Reward is unavailable')
    if item.get('kind') not in ('consumable', 'permanent') or not isinstance(item.get('name'), str) or not item['name']:
        raise RewardCommandError(409, 'Reward catalog is invalid')
    return item


def _mechanism(row, event):
    mechanisms = row.get('rewardMechanisms')
    if not isinstance(mechanisms, list):
        raise RewardCommandError(409, 'Reward policy is unavailable')
    matches = [item for item in mechanisms if isinstance(item, dict) and item.get('event') == event]
    if len(matches) != 1 or matches[0].get('enabled') is not True:
        raise RewardCommandError(403, 'Reward is unavailable')
    amount = matches[0].get('coins')
    if type(amount) is not int or not 0 < amount <= 10000:
        raise RewardCommandError(409, 'Reward policy is invalid')
    return amount


def _execute(database, uid, payload, action, values, run_transaction, mutate):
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
        profile = _profile(row)
        response = mutate(transaction, row, profile)
        transaction.update(root_ref, {'profile': profile})
        transaction.set(receipt_ref, {'ownerUid': uid, 'fingerprint': fingerprint,
                                      'response': deepcopy(response), 'createdAt': int(time.time() * 1000)})
        return response

    return run_transaction(database, command)


def claim_daily(database, verified_uid, payload, run_transaction, *, now_ms=None):
    uid = _identity(verified_uid)
    # now_ms is for trusted server/test injection only; never source it from payload.
    now_ms = int(time.time() * 1000) if now_ms is None else int(now_ms)
    day = datetime.fromtimestamp(now_ms / 1000, timezone(timedelta(hours=7))).date().isoformat()

    def mutate(_tx, row, profile):
        if profile.get('lastDailyClaimDay') == day:
            raise RewardCommandError(409, 'Daily reward already claimed')
        amount = _mechanism(row, 'DAILY_ATTENDANCE')
        profile['coins'] += amount
        profile['lastDailyClaimDay'] = day
        return {'day': day, 'awardedCoins': amount, 'coins': profile['coins']}

    return _execute(database, uid, payload, 'daily', {'day': day}, run_transaction, mutate)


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
                    {'notificationId': notification_id}, run_transaction, mutate)


def purchase_reward(database, verified_uid, payload, run_transaction):
    item_id = _identifier(payload, 'itemId')

    def mutate(_tx, row, profile):
        item = _catalog_item(row, item_id)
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
        return {'itemId': item_id, 'itemName': name, 'price': price, 'coins': profile['coins']}

    return _execute(database, verified_uid, payload, 'purchase', {'itemId': item_id}, run_transaction, mutate)


def equip_reward(database, verified_uid, payload, run_transaction):
    item_id = _identifier(payload, 'itemId')

    def mutate(_tx, row, profile):
        item = _catalog_item(row, item_id, 'permanent')
        group = item.get('group')
        field = {'titles': 'equippedTitle', 'themes': 'equippedTheme',
                 'frames': 'equippedFrame', 'pets': 'equippedPet'}.get(group)
        if field is None:
            raise RewardCommandError(403, 'Reward cannot be equipped')
        inventory = profile['inventory']
        name = item['name']
        if name not in inventory.get('permanents', []) or name in inventory.get('revokedPermanents', []):
            raise RewardCommandError(403, 'Reward is not owned')
        equipped = name.removeprefix('Danh hiệu: ') if group == 'titles' else name
        inventory[field] = equipped
        return {'itemId': item_id, 'equipped': equipped, 'slot': field}

    return _execute(database, verified_uid, payload, 'equip', {'itemId': item_id}, run_transaction, mutate)


def use_reward(database, verified_uid, payload, run_transaction):
    item_id = _identifier(payload, 'itemId')

    def mutate(_tx, row, profile):
        item = _catalog_item(row, item_id, 'consumable')
        name = item['name']
        consumables = profile['inventory'].setdefault('consumables', {})
        count = consumables.get(name, 0)
        if type(count) is not int or count < 1:
            raise RewardCommandError(403, 'Reward is not owned')
        if count == 1:
            consumables.pop(name)
        else:
            consumables[name] = count - 1
        return {'itemId': item_id, 'remaining': count - 1}

    return _execute(database, verified_uid, payload, 'use', {'itemId': item_id}, run_transaction, mutate)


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
