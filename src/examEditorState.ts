/** Compare persisted exam content, excluding editor UI state and server metadata. */
const sortedContent = (value: any): any => {
  if (Array.isArray(value)) return value.map(sortedContent);
  if (value && typeof value === 'object') {
    return Object.fromEntries(Object.keys(value).sort().map(key => [key, sortedContent(value[key])]));
  }
  return value;
};

export const examEditorContentJson = (quiz: any, normalize: (value: any) => any): string => {
  const { _activePassageTab, _showSettings, revision, updatedAt, ...content } = quiz || {};
  return JSON.stringify(sortedContent(normalize(JSON.parse(JSON.stringify(content)))));
};

export const reconcileExamEditorSave = (
  submitted: any,
  persisted: any,
  latest: any,
  comparable: (quiz: any) => string,
): { draft: any; dirty: boolean } => {
  const dirty = comparable(latest) !== comparable(submitted);
  const draft = dirty
    ? { ...latest, revision: persisted.revision, updatedAt: persisted.updatedAt }
    : { ...persisted, _activePassageTab: latest?._activePassageTab, _showSettings: latest?._showSettings };
  return { draft, dirty };
};
