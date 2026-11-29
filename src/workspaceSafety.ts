export const workspaceShapeValid = (value: any): boolean =>
  Array.isArray(value?.students) && (value.deletedStudentIds === undefined ||
    (Array.isArray(value.deletedStudentIds) && value.deletedStudentIds.every((id: any) =>
      (typeof id === 'string' && id.length > 0) || (typeof id === 'number' && Number.isFinite(id)))));

export const mayReplayWorkspaceMutation = (entry: any, now = Date.now()): boolean =>
  Number.isFinite(entry?.createdAt) && entry.createdAt > 0 &&
  entry.createdAt <= now + 5 * 60000 && now - entry.createdAt <= 24 * 3600000 &&
  (entry?.retryCount || 0) < 5 && !(Array.isArray(entry?.payload?.quizzes) && entry.payload.quizzes.length > 50);
