const workspaceCollections = [
  'students', 'history', 'transactions', 'schedules', 'quizResults',
  'topicAssignments', 'realExamPackages', 'questProgress', 'rewardCodes',
];

/** A cached empty document cannot establish that teacher data is truly empty. */
export const shouldWaitForWorkspaceServer = (data: any, fromCache: boolean, serverConfirmed: boolean): boolean =>
  fromCache && !serverConfirmed && workspaceCollections.every(field =>
    !Array.isArray(data?.[field]) || data[field].length === 0);
