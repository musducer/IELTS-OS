/** Resolve the candidate-facing label from the declared exam skill. */
export const examInstructionLabel = (type: unknown): string => {
  const skill = String(type ?? '').trim().toLowerCase();
  if (/\bintegrated\b/.test(skill)) return 'Integrated Test';
  if (/\blisten(?:ing)?\b/.test(skill)) return 'Academic Listening Test';
  if (/\bread(?:ing)?\b/.test(skill)) return 'Academic Reading Test';
  if (/\bwriting\b/.test(skill)) return 'Academic Writing Test';
  return 'IELTS Test';
};
