export interface StudentBootstrap {
  schemaVersion: 1;
  uid: string;
  profile: Record<string, unknown>;
  history: unknown[];
  results: unknown[];
  exams: unknown[];
  schedules: unknown[];
  sharedLinks: unknown[];
  topicAssignments: unknown[];
  questProgress: unknown[];
  realExamPackages: unknown[];
  giftCatalog: unknown[];
  rewardMechanisms: unknown[];
  liveSessions: unknown[];
  announcement: string;
}

// Mutation callers must keep a stable attempt/request ID until the server confirms it.
// A transport failure may happen after the server commits; this helper never retries.
export async function studentRequest<T = unknown>(
  expectedUid: string,
  getIdentity: () => Promise<{uid: string; token: string}>,
  currentUid: () => string | null,
  path: string,
  method: 'GET' | 'POST' | 'PUT',
  payload?: Record<string, unknown>,
  fetcher: typeof fetch = fetch,
  base = '',
  signal?: AbortSignal,
): Promise<T> {
  if (!expectedUid || currentUid() !== expectedUid) throw new Error('Account changed');
  if (!/^\/api\/student\/[A-Za-z0-9_/-]+$/.test(path)) throw new Error('Invalid student API path');
  const identity = await getIdentity();
  if (!identity.token) throw new Error('Student command requires sign-in');
  if (identity.uid !== expectedUid || currentUid() !== expectedUid) throw new Error('Account changed');
  const response = await fetcher(`${base}${path}`, {
    method, signal,
    headers: {
      Authorization: `Bearer ${identity.token}`,
      ...(method === 'GET' ? {} : {'Content-Type': 'application/json'}),
    },
    ...(method === 'GET' ? {} : {body: JSON.stringify(payload ?? {})}),
  });
  if (currentUid() !== expectedUid) throw new Error('Account changed');
  if (!response.ok) throw new Error(`Student command failed (${response.status})`);
  const result = await response.json();
  if (currentUid() !== expectedUid) throw new Error('Account changed');
  return result as T;
}

export async function fetchStudentBootstrap(
  expectedUid: string,
  getIdentity: () => Promise<{uid: string; token: string}>,
  currentUid: () => string | null,
  fetcher: typeof fetch = fetch,
  base = '',
  signal?: AbortSignal,
): Promise<StudentBootstrap> {
  if (!expectedUid || currentUid() !== expectedUid) throw new Error('Account changed');
  const identity = await getIdentity();
  if (!identity.token) throw new Error('Student bootstrap requires sign-in');
  if (identity.uid !== expectedUid || currentUid() !== expectedUid) throw new Error('Account changed');
  const response = await fetcher(`${base}/api/student/bootstrap`, {
    signal,
    headers: {Authorization: `Bearer ${identity.token}`},
  });
  if (currentUid() !== expectedUid) throw new Error('Account changed');
  if (!response.ok) throw new Error(`Student bootstrap failed (${response.status})`);
  const data = await response.json();
  if (currentUid() !== expectedUid) throw new Error('Account changed');
  const lists = ['history', 'results', 'exams', 'schedules', 'sharedLinks', 'topicAssignments',
    'questProgress', 'realExamPackages', 'giftCatalog', 'rewardMechanisms', 'liveSessions'];
  if (data?.schemaVersion !== 1 || data?.uid !== expectedUid || !data.profile ||
      typeof data.announcement !== 'string' || lists.some(key => !Array.isArray(data[key]))) {
    throw new Error('Student bootstrap identity mismatch or invalid response');
  }
  return data as StudentBootstrap;
}
