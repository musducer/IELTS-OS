/** IELTS scoring units are distinct from stored question objects. */
export const choiceIndex = (value: any): number | null => {
  const raw = String(value ?? '').trim();
  if (/^\d+$/.test(raw)) return Number(raw);
  if (/^[A-Z]$/i.test(raw)) return raw.toUpperCase().charCodeAt(0) - 65;
  return null;
};

export const normalizeChoiceMultipleIndexes = (value: any): number[] => {
  const raw = Array.isArray(value) ? value : (value === undefined || value === null || value === '' ? [] : [value]);
  return Array.from(new Set(raw.map(choiceIndex).filter((index): index is number => index !== null)));
};

export const getChoiceMultipleOutcome = (questions: any[], answers: Record<string, any> = {}) => {
  const correct = Array.from(new Set(questions.flatMap(question => normalizeChoiceMultipleIndexes(question?.correctAnswer))));
  const selected = Array.from(new Set(questions.flatMap(question => normalizeChoiceMultipleIndexes(answers?.[question?.id]))));
  const total = Math.max(1, correct.length || questions.reduce((sum, question) => sum + getQuestionPointCount(question), 0));
  const selectedCorrectly = selected.filter(index => correct.includes(index));
  const selectedIncorrectly = selected.filter(index => !correct.includes(index));
  const missing = correct.filter(index => !selected.includes(index));
  const score = selected.length > total ? 0 : selectedCorrectly.length;
  return { correct, selected, selectedCorrectly, selectedIncorrectly, missing, total, score,
    skipped: Math.max(0, total - selected.length),
    isFullyCorrect: score === total && selectedIncorrectly.length === 0 };
};

export const sameChoiceMultipleGroup = (question: any, nextQuestion: any, sectionById = new Map<string, number>()): boolean => {
  if (question?.type !== 'CHOICE_MULTIPLE' || nextQuestion?.type !== 'CHOICE_MULTIPLE' ||
      JSON.stringify(nextQuestion.options || []) !== JSON.stringify(question.options || []) ||
      (nextQuestion.passageIndex ?? null) !== (question.passageIndex ?? null) ||
      sectionById.get(nextQuestion.id) !== sectionById.get(question.id)) return false;
  const groupId = question.groupId;
  const nextGroupId = nextQuestion.groupId;
  if (groupId || nextGroupId) return Boolean(groupId && groupId === nextGroupId);
  for (const field of ['instruction', 'groupContext']) {
    const current = String(question[field] || '').trim();
    const following = String(nextQuestion[field] || '').trim();
    if (current && following && current !== following) return false;
  }
  return true;
};

export const getQuizScoringGroups = (questions: any[] = [], sectionById = new Map<string, number>()) => {
  const groups: {questions: any[]; isChoiceMultiple: boolean}[] = [];
  for (let index = 0; index < questions.length; index++) {
    const question = questions[index];
    if (question?.type !== 'CHOICE_MULTIPLE') {
      groups.push({questions: [question], isChoiceMultiple: false});
      continue;
    }
    const grouped = [question];
    let cursor = index + 1;
    while (cursor < questions.length && sameChoiceMultipleGroup(question, questions[cursor], sectionById)) {
      grouped.push(questions[cursor++]);
    }
    groups.push({questions: grouped, isChoiceMultiple: true});
    index = cursor - 1;
  }
  return groups;
};

export const getQuestionSectionMap = (quiz: any): Map<string, number> => {
  const map = new Map<string, number>();
  (Array.isArray(quiz?.sections) ? quiz.sections : []).forEach((section: any, index: number) =>
    (Array.isArray(section?.questions) ? section.questions : []).forEach((question: any) => {
      if (question?.id) map.set(question.id, index);
    }));
  return map;
};

export const getQuestionPointCount = (question: any): number => {
  if (question?.type !== 'CHOICE_MULTIPLE') return 1;
  if (!Array.isArray(question.correctAnswer)) {
    const publicWeight = Number(question.scoringUnitCount);
    return Number.isSafeInteger(publicWeight) && publicWeight > 0 ? publicWeight : 1;
  }
  const answers = question.correctAnswer.map(choiceIndex).filter((index: number | null): index is number => index !== null);
  return Math.max(1, new Set(answers).size);
};

export const countQuestionPoints = (questions: any[] = [], sectionById = new Map<string, number>()): number =>
  getQuizScoringGroups(questions, sectionById).reduce((total, group) =>
    total + (group.isChoiceMultiple ? getChoiceMultipleOutcome(group.questions).total : 1), 0);

export const countAnsweredPoints = (questions: any[] = [], answers: Record<string, any> = {}, sectionById = new Map<string, number>()): number =>
  getQuizScoringGroups(questions, sectionById).reduce((total, group) => {
    if (group.isChoiceMultiple) {
      const outcome = getChoiceMultipleOutcome(group.questions, answers);
      return total + Math.min(outcome.total, outcome.selected.length);
    }
    const answer = answers[group.questions[0]?.id];
    return total + (answer === undefined || answer === null || answer === '' ||
      (Array.isArray(answer) && answer.length === 0) ? 0 : 1);
  }, 0);

export const getQuizQuestionNumber = (questions: any[] = [], qId: string): number => {
  let number = 1;
  for (const question of questions) {
    if (question?.id === qId) return number;
    number += getQuestionPointCount(question);
  }
  return 1;
};

export const getQuizQuestionLabel = (questions: any[] = [], question: any): string => {
  const start = getQuizQuestionNumber(questions, question?.id);
  const end = start + getQuestionPointCount(question) - 1;
  return end > start ? `${start}-${end}` : `${start}`;
};
