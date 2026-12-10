import unittest

import docx

from api.index import parse_docx_to_quiz
from api.question_counting import answered_scoring_unit_count, scoring_unit_count, scoring_unit_weight
from api.student_commands import _score
from api.student_read_model import _quiz_category_breakdown, _quiz_question_count
from api.student_read_model import public_exam


class QuestionCountingTests(unittest.TestCase):
    def test_public_exam_keeps_choose_three_limit_without_leaking_key(self):
        quiz = {'id': 'test', 'questions': [{'id': 'multi', 'type': 'CHOICE_MULTIPLE',
                'options': ['A', 'B', 'C', 'D', 'E'], 'correctAnswer': [1, 3, 4]}]}
        safe = public_exam(quiz)
        self.assertEqual(safe['questions'][0]['scoringUnitCount'], 3)
        self.assertNotIn('correctAnswer', safe['questions'][0])
    def test_standard_forty_and_multiple_across_passages(self):
        ordinary = [{'type': 'BLANK', 'correctAnswer': 'yes'} for _ in range(40)]
        self.assertEqual(scoring_unit_count(ordinary), 40)
        sections = [
            {'questions': [{'type': 'CHOICE_MULTIPLE', 'correctAnswer': [0, 2], 'options': ['A', 'B', 'C']}]},
            {'questions': [{'type': 'CHOICE_MULTIPLE', 'correctAnswer': [1, 2, 3], 'options': ['A', 'B', 'C', 'D']}]},
        ]
        self.assertEqual(_quiz_question_count({'sections': sections}), 5)

    def test_single_object_choose_three_and_following_question(self):
        questions = [
            {'id': 'q1', 'type': 'CHOICE', 'correctAnswer': 0},
            {'id': 'q2', 'type': 'CHOICE_MULTIPLE', 'correctAnswer': [1, 3, 4], 'options': ['A', 'B', 'C', 'D', 'E']},
            {'id': 'q3', 'type': 'BLANK', 'correctAnswer': 'yes'},
        ]
        self.assertEqual([scoring_unit_weight(q) for q in questions], [1, 3, 1])
        self.assertEqual(scoring_unit_count(questions), 5)
        self.assertEqual(_quiz_question_count({'questions': questions}), 5)

    def test_legacy_adjacent_multiple_records_count_distinct_answers(self):
        options = ['A', 'B', 'C', 'D']
        questions = [
            {'type': 'CHOICE_MULTIPLE', 'correctAnswer': [1], 'options': options},
            {'type': 'CHOICE_MULTIPLE', 'correctAnswer': [3], 'options': options},
            {'type': 'BLANK', 'correctAnswer': 'yes'},
        ]
        self.assertEqual(scoring_unit_count(questions), 3)
        self.assertEqual(scoring_unit_count(questions[:2]), 2)

    def test_distinct_adjacent_multiple_groups_do_not_merge(self):
        options = ['A', 'B', 'C', 'D']
        questions = [
            {'id': 'first', 'type': 'CHOICE_MULTIPLE', 'groupId': 'group-1',
             'passageIndex': 0, 'options': options, 'correctAnswer': ['A', 'B']},
            {'id': 'second', 'type': 'CHOICE_MULTIPLE', 'groupId': 'group-2',
             'passageIndex': 0, 'options': options, 'correctAnswer': ['A', 'C']},
        ]
        answers = {'first': ['A', 'B'], 'second': ['A', 'C']}
        self.assertEqual(scoring_unit_count(questions), 4)
        self.assertEqual(answered_scoring_unit_count(questions, answers), 4)
        self.assertEqual(_score({'questions': questions}, answers), (4, 4, 0))
        self.assertEqual(_score({'questions': questions}, {'first': ['A', 'B']}), (2, 4, 2))

    def test_explicit_shared_group_and_legacy_records_still_merge(self):
        options = ['A', 'B', 'C']
        questions = [
            {'id': 'first', 'type': 'CHOICE_MULTIPLE', 'groupId': 'shared',
             'options': options, 'correctAnswer': ['A']},
            {'id': 'second', 'type': 'CHOICE_MULTIPLE', 'groupId': 'shared',
             'options': options, 'correctAnswer': ['C']},
        ]
        self.assertEqual(scoring_unit_count(questions), 2)
        self.assertEqual(_score({'questions': questions}, {'first': ['A'], 'second': ['C']}), (2, 2, 0))

    def test_legacy_multiple_records_with_distinct_instructions_split(self):
        options = ['A', 'B', 'C']
        questions = [
            {'id': 'first', 'type': 'CHOICE_MULTIPLE', 'instruction': 'Questions 1-2: Choose TWO',
             'options': options, 'correctAnswer': ['A', 'B']},
            {'id': 'second', 'type': 'CHOICE_MULTIPLE', 'instruction': 'Questions 3-4: Choose TWO',
             'options': options, 'correctAnswer': ['A', 'C']},
        ]
        self.assertEqual(scoring_unit_count(questions), 4)
        self.assertEqual(_score({'questions': questions}, {'first': ['A', 'B'], 'second': ['A', 'C']}), (4, 4, 0))

    def test_legacy_letter_keys_count_and_score_partial_credit(self):
        question = {'id': 'multi', 'type': 'CHOICE_MULTIPLE', 'options': ['A. one', 'B. two', 'C. three', 'D. four', 'E. five'],
                    'correctAnswer': ['B', 'D', 'E']}
        self.assertEqual(scoring_unit_weight(question), 3)
        for selected, expected in [(['B', 'D', 'E'], 3), (['B', 'D', 'A'], 2),
                                   (['B', 'A', 'C'], 1), (['A', 'C', 'F'], 0), ([], 0)]:
            self.assertEqual(_score({'questions': [question]}, {'multi': selected})[:2], (expected, 3))
        self.assertEqual(_score({'questions': [question]}, {'multi': [1, 3, 4]})[:2], (3, 3))
        self.assertEqual(_score({'questions': [question]}, {'multi': [1, 1, 3]})[:2], (2, 3))

    def test_sections_and_category_metadata_use_scoring_units(self):
        first = [{'type': 'BLANK', 'categoryId': 'R_NOTE_TABLE_SUMMARY'} for _ in range(2)]
        second = [{'type': 'CHOICE_MULTIPLE', 'correctAnswer': [0, 2, 4], 'categoryId': 'R_MCQ_MULTI'}]
        self.assertEqual(_quiz_question_count({'sections': [{'questions': first}, {'questions': second}]}), 5)
        self.assertEqual(_quiz_category_breakdown({'questions': first + second}), [
            {'categoryId': 'R_NOTE_TABLE_SUMMARY', 'label': 'R_NOTE_TABLE_SUMMARY', 'questionCount': 2},
            {'categoryId': 'R_MCQ_MULTI', 'label': 'R_MCQ_MULTI', 'questionCount': 3},
        ])

    def test_legacy_flat_questions_do_not_merge_across_passages(self):
        options = ['A', 'B', 'C']
        first = {'id': 'p1', 'type': 'CHOICE_MULTIPLE', 'correctAnswer': ['B'], 'options': options}
        second = {'id': 'p2', 'type': 'CHOICE_MULTIPLE', 'correctAnswer': ['B'], 'options': options}
        exam = {'questions': [first, second], 'sections': [
            {'questions': [first]}, {'questions': [second]},
        ]}
        self.assertEqual(_quiz_question_count(exam), 2)
        self.assertEqual(_score(exam, {'p1': ['B'], 'p2': ['B']})[:2], (2, 2))

    def test_docx_import_preserves_one_object_for_three_scoring_units(self):
        document = docx.Document()
        for line in ('[TITLE] Reading 40', '[TYPE] Reading', '[PASSAGE]', 'Passage text.', '[QUESTIONS]', '[BLANK]'):
            document.add_paragraph(line)
        for number in range(1, 38):
            document.add_paragraph(f'Question {number} answer')
            document.add_paragraph('*yes')
        document.add_paragraph('[CHOICE_MULTIPLE]')
        document.add_paragraph('Questions 38-40. Choose THREE letters, A-E.')
        document.add_paragraph('Question 38 Which three are correct?')
        for option in ('A. one', 'B. two', 'C. three', 'D. four', 'E. five'):
            document.add_paragraph(option)
        for key in ('*B', '*D', '*E'):
            document.add_paragraph(key)
        quiz = parse_docx_to_quiz(document)
        self.assertEqual(len(quiz['questions']), 38)
        self.assertEqual(quiz['questions'][-1]['questionNumber'], 38)
        self.assertEqual(quiz['questions'][-1]['correctAnswer'], [1, 3, 4])
        self.assertEqual(_quiz_question_count(quiz), 40)

    def test_docx_multiple_in_middle_keeps_following_number(self):
        document = docx.Document()
        for line in ('[TITLE] Middle group', '[TYPE] Reading', '[PASSAGE]', 'Passage text.', '[QUESTIONS]',
                     '[BLANK]', 'Question 1', '*yes', '[CHOICE_MULTIPLE]',
                     'Questions 2-4. Choose THREE letters, A-E.', 'Question 2 Which three?',
                     'A. one', 'B. two', 'C. three', 'D. four', 'E. five', '*B', '*D', '*E',
                     '[BLANK]', 'Question 5', '*no'):
            document.add_paragraph(line)
        quiz = parse_docx_to_quiz(document)
        self.assertEqual(len(quiz['questions']), 3)
        self.assertEqual([q['questionNumber'] for q in quiz['questions']], [1, 2, 5])
        self.assertEqual(_quiz_question_count(quiz), 5)

    def test_docx_adjacent_multiple_blocks_with_same_options_stay_distinct(self):
        document = docx.Document()
        for line in ('[TITLE] Two multiple groups', '[TYPE] Reading', '[PASSAGE]', 'Passage text.', '[QUESTIONS]',
                     '[CHOICE_MULTIPLE]', 'Questions 1-2. Choose TWO letters.', 'Question 1 First group',
                     'A. one', 'B. two', 'C. three', 'D. four', '*A', '*B',
                     '[CHOICE_MULTIPLE]', 'Questions 3-4. Choose TWO letters.', 'Question 3 Second group',
                     'A. one', 'B. two', 'C. three', 'D. four', '*A', '*C'):
            document.add_paragraph(line)
        quiz = parse_docx_to_quiz(document)
        self.assertEqual(len(quiz['questions']), 2)
        self.assertTrue(all(q.get('groupId') for q in quiz['questions']))
        self.assertNotEqual(quiz['questions'][0]['groupId'], quiz['questions'][1]['groupId'])
        reparsed = parse_docx_to_quiz(document)
        self.assertEqual([q['groupId'] for q in quiz['questions']], [q['groupId'] for q in reparsed['questions']])
        self.assertEqual([q['groupId'] for q in public_exam(quiz)['questions']],
                         [q['groupId'] for q in quiz['questions']])
        self.assertEqual(_quiz_question_count(quiz), 4)
        self.assertEqual(_score(quiz, {quiz['questions'][0]['id']: ['A', 'B'], quiz['questions'][1]['id']: ['A', 'C']}), (4, 4, 0))

    def test_docx_split_multiple_records_in_one_block_share_group_id(self):
        document = docx.Document()
        for line in ('[TITLE] Shared multiple group', '[TYPE] Reading', '[PASSAGE]', 'Passage text.', '[QUESTIONS]',
                     '[CHOICE_MULTIPLE]', 'Questions 1-2. Choose TWO letters.',
                     'Question 1 First correct option', 'A. one', 'B. two', 'C. three', '*A',
                     'Question 2 Second correct option', '*C'):
            document.add_paragraph(line)
        quiz = parse_docx_to_quiz(document)
        self.assertEqual(len(quiz['questions']), 2)
        self.assertTrue(quiz['questions'][0].get('groupId'))
        self.assertEqual(quiz['questions'][0].get('groupId'), quiz['questions'][1].get('groupId'))
        self.assertEqual(_quiz_question_count(quiz), 2)


if __name__ == '__main__':
    unittest.main()
