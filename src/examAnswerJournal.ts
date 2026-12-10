type DraftStorage = Pick<Storage, 'getItem' | 'setItem' | 'removeItem'>;

type AnswerJournal = {
  quizId: string;
  startTime: number;
  answers: Record<string, string>;
};

const readJournal = (storage: DraftStorage, key: string): AnswerJournal | null => {
  try {
    const value = JSON.parse(storage.getItem(key) || 'null');
    if (!value || typeof value.quizId !== 'string' || !Number.isFinite(value.startTime)
        || !value.answers || typeof value.answers !== 'object' || Array.isArray(value.answers)) return null;
    return value as AnswerJournal;
  } catch { return null; }
};

/** A small synchronous journal closes the gap before React and server autosave run. */
export const writeExamAnswerJournal = (
  storage: DraftStorage, key: string, quizId: string, startTime: number, questionId: string, answer: string,
): void => {
  if (!key || !quizId || !Number.isFinite(startTime) || startTime <= 0 || !questionId) return;
  const previous = readJournal(storage, key);
  const answers = previous?.quizId === quizId && previous.startTime === startTime ? previous.answers : {};
  try { storage.setItem(key, JSON.stringify({ quizId, startTime, answers: { ...answers, [questionId]: answer } })); } catch {}
};

export const mergeExamAnswerJournal = (
  storage: DraftStorage, key: string, quizId: string, startTime: number, savedAnswers: Record<string, any>,
): Record<string, any> => {
  const journal = readJournal(storage, key);
  if (!journal || journal.quizId !== quizId || journal.startTime !== startTime) return savedAnswers;
  return { ...savedAnswers, ...journal.answers };
};

export const clearExamAnswerJournal = (storage: DraftStorage, key: string): void => {
  try { storage.removeItem(key); } catch {}
};
