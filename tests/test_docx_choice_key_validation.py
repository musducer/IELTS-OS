"""A malformed MCQ key must not silently become option A."""
import unittest

import docx

from api.index import docx_quiz_validation_error, parse_docx_to_quiz


def _quiz(answer_line=None):
    document = docx.Document()
    lines = ['[TITLE] MCQ key validation', '[TYPE] Reading', '[PASSAGE]',
             'Passage text.', '[QUESTIONS]', '[CHOICE]', 'Question 1. Choose one.',
             'A. First option', 'B. Second option']
    if answer_line is not None:
        lines.append(answer_line)
    for line in lines:
        document.add_paragraph(line)
    return parse_docx_to_quiz(document)


class DocxChoiceKeyValidationTests(unittest.TestCase):
    def test_explicit_a_remains_valid_index_zero(self):
        quiz = _quiz('*A')
        self.assertEqual(quiz['questions'][0]['correctAnswer'], 0)
        self.assertIsNone(docx_quiz_validation_error(quiz))

    def test_missing_key_is_rejected_instead_of_defaulting_to_a(self):
        quiz = _quiz()
        self.assertNotEqual(quiz['questions'][0]['correctAnswer'], 0)
        self.assertIn('1', docx_quiz_validation_error(quiz) or '')

    def test_unmatched_key_is_rejected_instead_of_defaulting_to_a(self):
        quiz = _quiz('*Z')
        self.assertNotEqual(quiz['questions'][0]['correctAnswer'], 0)
        self.assertIn('1', docx_quiz_validation_error(quiz) or '')


if __name__ == '__main__':
    unittest.main()
