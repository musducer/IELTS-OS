"""Apply a verified plan to an OFFLINE staging export. Never connects to Firebase.

The output is a new JSON export; the input export and legacy documents stay intact.
Project and service-account markers are safety checks, not authentication.
"""
import argparse
import hashlib
import json
from pathlib import Path
import re


def _read_json(path):
    return json.loads(Path(path).read_text(encoding='utf-8'))


def _canonical(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(',', ':'))


def _digest(value):
    return hashlib.sha256(_canonical(value).encode('utf-8')).hexdigest()


def _valid_destination(path):
    parts = path.split('/')
    if any(not part or part in ('.', '..') for part in parts):
        return False
    return ((len(parts) == 2 and parts[0] in ('ielts_students', 'ielts_private_exams', 'ielts_private_packages'))
            or (len(parts) == 4 and parts[0] == 'ielts_students'
                and parts[2] in ('exam_content', 'writingDrafts', 'cards')))


def apply_plan(source_path, plan_path, export_path, output_path, *, expected_source_sha256,
               staging_project, service_account_email, dry_run=True):
    paths = [Path(path).resolve() for path in (source_path, plan_path, export_path, output_path)]
    if len(set(paths)) != 4:
        raise ValueError('Input and output paths must be distinct')
    if not re.search(r'(^|[-_])staging($|[-_])', staging_project, re.IGNORECASE):
        raise ValueError('Only an explicitly named staging project is allowed')
    if service_account_email != f'migration@{staging_project}.iam.gserviceaccount.com':
        raise ValueError('Staging migration service-account marker mismatch')

    source, plan, export = (_read_json(path) for path in paths[:3])
    source_digest = hashlib.sha256(json.dumps(source, sort_keys=True).encode('utf-8')).hexdigest()
    if (not re.fullmatch(r'[0-9a-f]{64}', expected_source_sha256)
            or source_digest != expected_source_sha256
            or plan.get('sourceSha256') != source_digest):
        raise ValueError('Source digest mismatch')
    documents = plan.get('documents')
    if (not isinstance(documents, dict) or plan.get('deletes') != []
            or plan.get('planSha256') != _digest(documents)
            or plan.get('counts', {}).get('documents') != len(documents)
            or any(not isinstance(path, str) or not _valid_destination(path) for path in documents)):
        raise ValueError('Invalid or destructive migration plan')
    if (export.get('projectId') != staging_project or export.get('serviceAccountEmail') != service_account_email
            or not isinstance(export.get('documents'), dict)):
        raise ValueError('Staging export identity mismatch')

    merged = dict(export['documents'])
    added = 0
    for path, value in documents.items():
        if path in merged:
            if merged[path] != value:
                raise ValueError('Destination collision; export left unchanged')
        else:
            merged[path] = value
            added += 1
    result = dict(export)
    result['documents'] = merged
    result['migration'] = {'sourceSha256': source_digest, 'planSha256': plan['planSha256']}
    serialized = json.dumps(result, ensure_ascii=False, sort_keys=True, indent=2) + '\n'
    output = paths[3]
    if output.exists() and output.read_text(encoding='utf-8') != serialized:
        raise ValueError('Output exists with different content; never overwrite an export')
    if not dry_run and not output.exists():
        with output.open('x', encoding='utf-8') as file:
            file.write(serialized)
    return {'documentsAdded': added, 'documentsTotal': len(merged),
            'planSha256': plan['planSha256'], 'cloudWrites': 0, 'deletes': 0,
            'exportWritten': not dry_run}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source', required=True)
    parser.add_argument('--plan', required=True)
    parser.add_argument('--staging-export', required=True)
    parser.add_argument('--output', required=True)
    parser.add_argument('--expected-source-sha256', required=True)
    parser.add_argument('--staging-project', required=True)
    parser.add_argument('--service-account-email', required=True)
    parser.add_argument('--apply', action='store_true', help='Write a new offline export; default is dry run')
    args = parser.parse_args()
    try:
        summary = apply_plan(args.source, args.plan, args.staging_export, args.output,
                             expected_source_sha256=args.expected_source_sha256,
                             staging_project=args.staging_project,
                             service_account_email=args.service_account_email,
                             dry_run=not args.apply)
    except (ValueError, OSError, json.JSONDecodeError) as exc:
        parser.error(str(exc))
    print(json.dumps(summary, sort_keys=True))


if __name__ == '__main__':
    main()
