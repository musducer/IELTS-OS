import copy
import json
import tempfile
import unittest
from pathlib import Path
from tools.apply_security_migration import apply_plan
from tools.prepare_security_migration import build_plan
from api.security_projection import build_refresh_plan


def fixture():
    return {'workspace': {'students': [{'id': 'a', 'email': 'a@example.test'}, {'id': 'b', 'email': 'b@example.test'}],
        'history': [{'studentId': 'a', 'notes': 'private-a'}, {'studentId': 'b', 'notes': 'private-b'}],
        'quizResults': [{'id': 'r-a', 'studentId': 'a'}, {'id': 'r-b', 'studentId': 'b'}]},
        'users': [{'uid': 'uid-a', 'email': 'a@example.test'}, {'uid': 'uid-b', 'email': 'b@example.test'}],
        'quizzes': [{'id': 'q', 'active': True, 'questions': [{'id': '1', 'correctAnswer': 'private-key', 'explanation': 'private-explanation'}],
                     'sections': [{'questions': [{'correctAnswer': 1}]}]}]}


class SecurityMigrationTests(unittest.TestCase):
    def test_unknown_and_manual_explanation_fields_are_private(self):
        p = fixture()
        p['quizzes'][0]['questions'][0].update(manualExplanation='secret', futureAnswerKey='secret')
        safe = build_plan(p)['documents']['ielts_students/uid-a/exam_content/q']['questions'][0]
        self.assertNotIn('manualExplanation', safe)
        self.assertNotIn('futureAnswerKey', safe)

    def test_public_diagram_geometry_survives_without_solution(self):
        p = fixture()
        p['quizzes'][0]['questions'][0].update(questionNumber=1,
            mapSlots={'1': {'questionNumber': 1, 'x': 20, 'y': 40, 'correctAnswer': 'secret'}},
            diagramImageMode='BOXES', diagramImageBounds={'x': 0, 'y': 0, 'width': 100, 'height': 80},
            diagramBoxes={'1': {'questionNumber': 1, 'x': 12, 'y': 24, 'html': '<b>visible label</b>', 'answer': 'secret'}})
        safe = build_plan(p)['documents']['ielts_students/uid-a/exam_content/q']['questions'][0]
        self.assertEqual(safe['questionNumber'], 1)
        self.assertEqual(safe['mapSlots']['1']['x'], 20)
        self.assertEqual(safe['diagramImageBounds']['height'], 80)
        self.assertEqual(safe['diagramBoxes']['1']['html'], '<b>visible label</b>')
        self.assertNotIn('secret', str(safe))

    def test_duplicate_student_identity_is_rejected(self):
        p = fixture(); p['workspace']['students'][1]['id'] = 'a'
        with self.assertRaises(ValueError): build_plan(p)

    def test_duplicate_quiz_identity_is_rejected(self):
        p = fixture(); p['quizzes'].append(copy.deepcopy(p['quizzes'][0]))
        with self.assertRaises(ValueError): build_plan(p)

    def test_duplicate_draft_destination_is_rejected(self):
        p = fixture(); p['drafts'] = [{'id': 'draft', 'ownerEmail': 'a@example.test'}] * 2
        with self.assertRaises(ValueError): build_plan(p)

    def test_private_data_and_nested_keys_are_not_in_student_view(self):
        p = build_plan(fixture())
        a = p['documents']['ielts_students/uid-a']
        self.assertEqual([r['id'] for r in a['results']], ['r-a'])
        self.assertEqual([r['notes'] for r in a['history']], ['private-a'])
        public = p['documents']['ielts_students/uid-a/exam_content/q']
        self.assertNotIn('correctAnswer', public['questions'][0])
        self.assertNotIn('explanation', public['questions'][0])
        self.assertNotIn('correctAnswer', public['sections'][0]['questions'][0])
        self.assertEqual(p['documents']['ielts_private_exams/q']['questions'][0]['correctAnswer'], 'private-key')

    def test_missing_mapping_fails_before_returning_partial_plan(self):
        p = fixture(); p['users'].pop()
        with self.assertRaises(ValueError): build_plan(p)

    def test_deterministic_non_destructive_and_does_not_mutate_source(self):
        src = fixture(); before = copy.deepcopy(src)
        first, second = build_plan(src), build_plan(src)
        self.assertEqual(src, before); self.assertEqual(first['planSha256'], second['planSha256'])
        self.assertEqual(first['deletes'], [])

    def test_specific_and_unpublished_exam_not_exposed(self):
        p = fixture(); p['quizzes'][0].update(audience='SPECIFIC', targetStudentIds=['a'])
        result = build_plan(p)
        self.assertNotIn('ielts_students/uid-b/exam_content/q', result['documents'])
        self.assertNotIn('targetStudentIds', result['documents']['ielts_students/uid-a/exam_content/q'])
        p['quizzes'][0]['active'] = False
        self.assertNotIn('ielts_students/uid-a/exam_content/q', build_plan(p)['documents'])

    def test_unknown_audience_fails_closed(self):
        p = fixture(); p['quizzes'][0]['audience'] = 'UNRECOGNIZED'
        with self.assertRaises(ValueError): build_plan(p)

    def test_orphan_result_and_draft_owner_fail(self):
        p = fixture(); p['workspace']['quizResults'].append({'studentId': 'missing'})
        with self.assertRaises(ValueError): build_plan(p)
        p = fixture(); p['drafts'] = [{'id': 'd', 'ownerEmail': 'missing@example.test'}]
        with self.assertRaises(ValueError): build_plan(p)

    def test_student_feature_projection_excludes_other_student_and_private_fields(self):
        p = fixture(); w = p['workspace']
        w['topicAssignments'] = [
            {'id': 'topic-a', 'audience': 'SPECIFIC', 'targetStudentIds': ['a'], 'createdBy': 'private-teacher',
             'description': {'text': 'Visible', 'targetStudentIds': ['b']},
             'nodes': [{'testId': 'q'}], 'rewards': []},
            {'id': 'topic-b', 'audience': 'SPECIFIC', 'targetStudentIds': ['b'], 'nodes': [{'testId': 'q'}], 'rewards': []}]
        w['questProgress'] = [{'studentId': 'a', 'topicAssignmentId': 'topic-a', 'currentStreak': 1,
                               'privateOwnerId': 'b', 'attempts': {'n': [{'id': 'try-a', 'resultId': 'r-a',
                                                                       'otherStudentId': 'b'}]}},
                              {'studentId': 'b', 'topicAssignmentId': 'topic-b', 'currentStreak': 2}]
        w['realExamPackages'] = [{'id': 'pkg-a', 'active': True, 'audience': 'SPECIFIC', 'targetStudentIds': ['a'],
                                  'quizIds': ['q'], 'passcode': 'secret'},
                                 {'id': 'pkg-b', 'active': True, 'audience': 'SPECIFIC', 'targetStudentIds': ['b'], 'quizIds': ['q']}]
        w['schedules'] = [{'id': 'schedule-a', 'studentId': 'a', 'billed': True,
                           'materials': [{'id': 'm', 'url': 'https://example.test', 'privateOwnerId': 'b'}]},
                          {'id': 'schedule-b', 'studentId': 'b'}]
        w['sharedLinks'] = [{'id': 'link-all', 'audience': 'ALL_STUDENTS', 'url': 'public'},
                            {'id': 'link-a', 'audience': 'SPECIFIC_STUDENT', 'targetStudentId': 'a', 'url': 'A'},
                            {'id': 'link-b', 'audience': 'SPECIFIC_STUDENT', 'targetStudentId': 'b', 'url': 'B'},
                            {'id': 'link-teacher', 'audience': 'TEACHERS', 'url': 'secret'}]
        w['giftCatalog'] = [{'id': 'gift', 'name': 'Gift', 'price': 5}]
        w['rewardMechanisms'] = [{'id': 'reward', 'event': 'QUIZ', 'coins': 10}]
        w['announcement'] = 'Welcome'
        p['liveArena'] = {'sessions': [{'studentId': 'a', 'id': 'live-a'}, {'studentId': 'b', 'id': 'live-b'}]}
        docs = build_plan(p)['documents']; a = docs['ielts_students/uid-a']; b = docs['ielts_students/uid-b']
        self.assertEqual([x['id'] for x in a['topicAssignments']], ['topic-a'])
        self.assertEqual([x['id'] for x in b['topicAssignments']], ['topic-b'])
        self.assertEqual([x['currentStreak'] for x in a['questProgress']], [1])
        self.assertNotIn('privateOwnerId', a['questProgress'][0])
        self.assertNotIn('otherStudentId', a['questProgress'][0]['attempts']['n'][0])
        self.assertEqual([x['id'] for x in a['realExamPackages']], ['pkg-a'])
        self.assertNotIn('passcode', a['realExamPackages'][0])
        self.assertNotIn('targetStudentIds', a['topicAssignments'][0])
        self.assertNotIn('createdBy', a['topicAssignments'][0])
        self.assertNotIn('description', a['topicAssignments'][0])
        self.assertNotIn('billed', a['schedules'][0])
        self.assertNotIn('privateOwnerId', a['schedules'][0]['materials'][0])
        self.assertEqual([x['id'] for x in a['sharedLinks']], ['link-all', 'link-a'])
        self.assertEqual([x['id'] for x in a['liveSessions']], ['live-a'])
        self.assertEqual(a['giftCatalog'][0]['price'], 5)
        self.assertEqual(a['rewardMechanisms'][0]['coins'], 10)
        self.assertEqual(a['announcement'], 'Welcome')

    def test_writing_draft_uses_composite_legacy_id(self):
        p = fixture(); p['drafts'] = [{'ownerEmail': 'A@example.test', 'quizId': 'q', 'attemptId': 'Attempt 1', 'answers': {}}]
        docs = build_plan(p)['documents']
        self.assertIn('ielts_students/uid-a/writingDrafts/a%40example.test__q__attempt%201', docs)

    def test_nested_assignment_secrets_and_cross_audience_exam_fail_closed(self):
        p = fixture(); p['quizzes'][0].update(audience='SPECIFIC', targetStudentIds=['a'])
        p['workspace']['topicAssignments'] = [{'id': 't', 'audience': 'SPECIFIC', 'targetStudentIds': ['a'],
            'nodes': [{'id': 'n', 'testId': 'q', 'title': 'Visible', 'correctAnswer': 'secret',
                       'description': {'text': 'Visible', 'passcode': 'secret', 'targetStudentIds': ['b']}}],
            'rewards': [{'id': 'r', 'type': 'milestone', 'rewardValue': {'name': 'gift', 'passcode': 'secret'},
                         'teacherNote': 'secret'}]}]
        safe = build_plan(p)['documents']['ielts_students/uid-a']['topicAssignments'][0]
        self.assertNotIn('correctAnswer', safe['nodes'][0])
        self.assertNotIn('description', safe['nodes'][0])
        self.assertNotIn('teacherNote', safe['rewards'][0])
        self.assertNotIn('rewardValue', safe['rewards'][0])
        p['workspace']['topicAssignments'][0]['targetStudentIds'] = ['b']
        with self.assertRaises(ValueError): build_plan(p)

    def test_apply_dry_run_and_idempotent_export_preserve_source(self):
        source = fixture(); plan = build_plan(source)
        export = {'projectId': 'ielts-staging', 'serviceAccountEmail': 'migration@ielts-staging.iam.gserviceaccount.com',
                  'documents': {'ielts_workspace/trung_linh_data': {'legacy': True}}}
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source_path, plan_path, export_path, target_path = [root / name for name in ('source.json', 'plan.json', 'export.json', 'target.json')]
            source_path.write_text(json.dumps(source), encoding='utf-8')
            plan_path.write_text(json.dumps(plan), encoding='utf-8')
            export_path.write_text(json.dumps(export), encoding='utf-8')
            args = (source_path, plan_path, export_path, target_path)
            meta = apply_plan(*args, expected_source_sha256=plan['sourceSha256'],
                              staging_project='ielts-staging', service_account_email=export['serviceAccountEmail'], dry_run=True)
            self.assertEqual(meta['cloudWrites'], 0)
            self.assertFalse(target_path.exists())
            apply_plan(*args, expected_source_sha256=plan['sourceSha256'], staging_project='ielts-staging',
                       service_account_email=export['serviceAccountEmail'], dry_run=False)
            first = target_path.read_bytes()
            apply_plan(*args, expected_source_sha256=plan['sourceSha256'], staging_project='ielts-staging',
                       service_account_email=export['serviceAccountEmail'], dry_run=False)
            self.assertEqual(target_path.read_bytes(), first)
            self.assertEqual(json.loads(export_path.read_text(encoding='utf-8')), export)
            self.assertEqual(json.loads(target_path.read_text(encoding='utf-8'))['documents']['ielts_workspace/trung_linh_data'], {'legacy': True})

    def test_apply_rejects_wrong_digest_production_and_collisions(self):
        source = fixture(); plan = build_plan(source)
        export = {'projectId': 'ielts-staging', 'serviceAccountEmail': 'migration@ielts-staging.iam.gserviceaccount.com',
                  'documents': {'ielts_students/uid-a': {'different': True}}}
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            paths = [root / name for name in ('source.json', 'plan.json', 'export.json', 'target.json')]
            for path, obj in zip(paths, [source, plan, export]): path.write_text(json.dumps(obj), encoding='utf-8')
            source_path, plan_path, export_path, target_path = paths
            base = dict(expected_source_sha256=plan['sourceSha256'], staging_project='ielts-staging',
                        service_account_email=export['serviceAccountEmail'], dry_run=False)
            with self.assertRaises(ValueError): apply_plan(*paths, **{**base, 'expected_source_sha256': '0'*64})
            with self.assertRaises(ValueError): apply_plan(*paths, **{**base, 'staging_project': 'ielts-production'})
            with self.assertRaises(ValueError): apply_plan(*paths, **base)
            self.assertFalse(target_path.exists())

    def test_refresh_plan_marks_removed_exam_and_student_views_without_deleting(self):
        source = fixture(); prior = build_plan(source)['documents']
        source['quizzes'][0]['active'] = False
        source['workspace']['students'].pop()
        source['workspace']['history'] = [source['workspace']['history'][0]]
        source['workspace']['quizResults'] = [source['workspace']['quizResults'][0]]
        source['users'].pop()
        refresh = build_refresh_plan(source, prior)
        self.assertIn('ielts_students/uid-a/exam_content/q', refresh['staleExamContentIds'])
        self.assertIn('ielts_students/uid-b', refresh['staleStudentIds'])
        self.assertEqual(refresh['writes']['ielts_students/uid-a/exam_content/q']['active'], False)
        self.assertEqual(refresh['writes']['ielts_students/uid-b']['schemaVersion'], 0)
        self.assertNotIn('deletes', refresh)

    def test_refresh_refuses_existing_owner_mismatch(self):
        source = fixture(); prior = build_plan(source)['documents']
        prior['ielts_students/uid-a']['ownerUid'] = 'uid-b'
        with self.assertRaises(ValueError): build_refresh_plan(source, prior)

    def test_refresh_is_noop_when_export_matches_desired_projection(self):
        source = fixture(); prior = build_plan(source)['documents']
        refresh = build_refresh_plan(source, prior)
        self.assertEqual(refresh['writes'], {})
        self.assertEqual(refresh['staleExamContentIds'], [])
        self.assertEqual(refresh['refreshSha256'], build_refresh_plan(source, prior)['refreshSha256'])

    def test_private_package_policy_and_distinct_historical_attempt_counts(self):
        source = fixture()
        source['workspace']['realExamPackages'] = [{'id': 'pkg', 'active': True, 'quizIds': ['q'],
                                                     'passcode': 'private', 'targetStudentIds': ['a']}]
        source['workspace']['quizResults'] += [
            {'studentId': 'a', 'realExamPackageId': 'pkg', 'realExamAttemptId': 'attempt-1'},
            {'studentId': 'a', 'realExamPackageId': 'pkg', 'realExamAttemptId': 'attempt-1'},
            {'studentId': 'a', 'realExamPackageId': 'pkg', 'realExamAttemptId': 'attempt-2'}]
        plan = build_plan(source)['documents']
        self.assertEqual(plan['ielts_students/uid-a']['packageAttemptCounts'], {'pkg': 2})
        self.assertEqual(plan['ielts_students/uid-b']['packageAttemptCounts'], {'pkg': 0})
        self.assertEqual(plan['ielts_private_packages/pkg']['passcode'], 'private')
        self.assertNotIn('passcode', plan['ielts_students/uid-a']['realExamPackages'][0])
        source['workspace']['quizResults'].append({'studentId': 'a', 'realExamPackageId': 'pkg'})
        with self.assertRaises(ValueError): build_plan(source)
