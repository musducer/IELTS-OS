"""Count IELTS scoring units without changing stored question objects."""


def choice_option_indexes(value, options=None):
    values = value if isinstance(value, list) else [value]
    indexes = set()
    option_list = options if isinstance(options, list) else []
    for item in values:
        if isinstance(item, bool):
            continue
        raw = str(item).strip()
        try:
            number = int(item)
        except (TypeError, ValueError):
            number = -1
        if raw == str(number) and number >= 0 and (not option_list or number < len(option_list)):
            indexes.add(number)
            continue
        if len(raw) == 1 and raw.isalpha():
            number = ord(raw.upper()) - 65
            if 0 <= number < len(option_list):
                indexes.add(number)
                continue
        for number, option in enumerate(option_list):
            text = str(option).strip().casefold()
            if (raw.casefold() == text or
                    (len(text) > 3 and text[0].isalpha() and text[1] in '.)'
                     and raw.casefold() == text[2:].strip())):
                indexes.add(number)
                break
    return indexes


def _authoritative_answer_count(question):
    answer = question.get('correctAnswer')
    indexes = choice_option_indexes(answer, question.get('options'))
    if indexes:
        return len(indexes)
    values = answer if isinstance(answer, list) else [answer]
    return len({str(value).strip().casefold() for value in values if value not in (None, '')})


def scoring_unit_weight(question):
    if not isinstance(question, dict) or question.get('type') != 'CHOICE_MULTIPLE':
        return 1
    return max(1, _authoritative_answer_count(question))


def same_choice_multiple_group(question, next_question):
    """Keep legacy shared-bank records together, but honor explicit group boundaries."""
    if (not isinstance(question, dict) or not isinstance(next_question, dict)
            or question.get('type') != 'CHOICE_MULTIPLE'
            or next_question.get('type') != 'CHOICE_MULTIPLE'
            or (next_question.get('options') or []) != (question.get('options') or [])
            or next_question.get('passageIndex') != question.get('passageIndex')):
        return False
    group_id = question.get('groupId')
    next_group_id = next_question.get('groupId')
    if group_id or next_group_id:
        return bool(group_id and group_id == next_group_id)
    # Older imports have no groupId. Distinct nonempty block instructions or
    # contexts are an unambiguous boundary; missing metadata stays compatible.
    for field in ('instruction', 'groupContext'):
        current = str(question.get(field) or '').strip()
        following = str(next_question.get(field) or '').strip()
        if current and following and current != following:
            return False
    return True


def scoring_unit_count(questions):
    """Match the scorer's adjacent shared-bank multiple-selection grouping."""
    if not isinstance(questions, list):
        return 0
    total = index = 0
    while index < len(questions):
        question = questions[index]
        index += 1
        if not isinstance(question, dict) or question.get('type') != 'CHOICE_MULTIPLE':
            total += 1
            continue
        group = [question]
        answers = choice_option_indexes(question.get('correctAnswer'), question.get('options'))
        while index < len(questions):
            next_question = questions[index]
            if not same_choice_multiple_group(question, next_question):
                break
            answers.update(choice_option_indexes(next_question.get('correctAnswer'), next_question.get('options')))
            group.append(next_question)
            index += 1
        total += max(1, len(answers) if answers else sum(_authoritative_answer_count(q) for q in group))
    return total


def answered_scoring_unit_count(questions, answers):
    """Count filled IELTS scoring units, capped by each question's answer key."""
    if not isinstance(questions, list) or not isinstance(answers, dict):
        return 0
    answered = index = 0
    while index < len(questions):
        question = questions[index]
        index += 1
        if not isinstance(question, dict):
            continue
        if question.get('type') != 'CHOICE_MULTIPLE':
            if answers.get(str(question.get('id'))) not in (None, '', []):
                answered += 1
            continue
        group = [question]
        while index < len(questions):
            next_question = questions[index]
            if not same_choice_multiple_group(question, next_question):
                break
            group.append(next_question)
            index += 1
        selected = set().union(*(choice_option_indexes(answers.get(str(q.get('id'))), q.get('options')) for q in group))
        answered += min(scoring_unit_count(group), len(selected))
    return answered


def scoring_questions_with_section_boundaries(exam):
    """Restore missing passage indexes on legacy flat arrays when sections align."""
    questions = exam.get('questions') if isinstance(exam, dict) else None
    if not isinstance(questions, list):
        return []
    sections = exam.get('sections')
    if not isinstance(sections, list) or not sections:
        return questions
    indexed = []
    for passage_index, section in enumerate(sections):
        if not isinstance(section, dict) or not isinstance(section.get('questions'), list):
            return questions
        for question in section['questions']:
            if not isinstance(question, dict):
                return questions
            indexed.append((question.get('id'), passage_index))
    if len(indexed) != len(questions) or any(not isinstance(question, dict) or
            question.get('id') != indexed[index][0] for index, question in enumerate(questions)):
        return questions
    return [{**question, 'passageIndex': question.get('passageIndex', indexed[index][1])}
            for index, question in enumerate(questions)]
