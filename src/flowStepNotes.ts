export type FlowStepNoteSource = { qid: string; secIdx: number; field: string; html: string };

export const flowStepNoteHtml = (question: any, stepIndex: number): string =>
  String(question?.flowStepOverrides?.[stepIndex] ?? question?.flowSteps?.[stepIndex]?.html ?? '');

const sameRenderedFlowSource = (previous: any, question: any): boolean => {
  if (!previous || !question || !Array.isArray(previous.flowSteps) || !Array.isArray(question.flowSteps)) return false;
  const firstId = previous.groupId;
  const nextId = question.groupId;
  return previous.type === question.type
    && previous.passageIndex === question.passageIndex
    && previous.instruction === question.instruction
    && previous.groupContext === question.groupContext
    && (!(firstId || nextId) || (firstId && firstId === nextId))
    && JSON.stringify(previous.flowSteps) === JSON.stringify(question.flowSteps);
};

/** The renderer reads static steps from the first question in a shared Flow-chart group. */
export const flowStepNoteSources = (
  questions: any[], sectionIndex: (question: any) => number,
): FlowStepNoteSource[] => {
  const sources: FlowStepNoteSource[] = [];
  (questions || []).forEach((question, index) => {
    if (!Array.isArray(question?.flowSteps) || sameRenderedFlowSource(questions[index - 1], question)) return;
    question.flowSteps.forEach((step: any, stepIndex: number) => {
      if (step?.questionNumber != null || step?.q) return;
      const html = flowStepNoteHtml(question, stepIndex);
      if (html.includes('student-note-hl')) {
        sources.push({ qid: String(question.id), secIdx: sectionIndex(question),
          field: `flowStep:${stepIndex}`, html });
      }
    });
  });
  return sources;
};
