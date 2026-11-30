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

export class StudentApiError extends Error {
  status: number;
  detail: string;
  constructor(status: number, detail: string) {
    super(detail || `Student command failed (${status})`);
    this.name = 'StudentApiError';
    this.status = status;
    this.detail = detail || `Student command failed (${status})`;
  }
}

export function makeStudentCommandId(prefix: string): string {
  const safePrefix = String(prefix || 'cmd').replace(/[^A-Za-z0-9_-]/g, '').slice(0, 24) || 'cmd';
  const rand = typeof crypto !== 'undefined' && typeof crypto.randomUUID === 'function'
    ? crypto.randomUUID().replace(/-/g, '').slice(0, 12)
    : Math.random().toString(36).slice(2, 12);
  return `${safePrefix}_${Date.now()}_${rand}`;
}

async function readErrorDetail(response: Response, fallback: string): Promise<string> {
  try {
    const body = await response.json();
    if (typeof body?.detail === 'string' && body.detail.trim()) return body.detail.trim();
    if (typeof body?.detail?.message === 'string' && body.detail.message.trim()) return body.detail.message.trim();
  } catch { /* non-JSON error body */ }
  return fallback;
}

// Mutation callers must keep a stable attempt/request ID until the server confirms it.
// A transport failure may happen after the server commits; this helper never retries automatically.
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
  if (!/^\/api\/student\/[A-Za-z0-9_.:/-]+$/.test(path) || path.includes('..')) throw new Error('Invalid student API path');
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
  if (!response.ok) {
    const detail = await readErrorDetail(response, `Student command failed (${response.status})`);
    throw new StudentApiError(response.status, detail);
  }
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
  if (!response.ok) {
    const detail = await readErrorDetail(response, `Student bootstrap failed (${response.status})`);
    throw new StudentApiError(response.status, detail);
  }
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

export async function teacherRefreshProjections(
  expectedUid: string,
  getIdentity: () => Promise<{uid: string; token: string}>,
  currentUid: () => string | null,
  fetcher: typeof fetch = fetch,
  base = '',
): Promise<Record<string, unknown>> {
  if (!expectedUid || currentUid() !== expectedUid) throw new Error('Account changed');
  const identity = await getIdentity();
  if (!identity.token) throw new Error('Teacher refresh requires sign-in');
  if (identity.uid !== expectedUid || currentUid() !== expectedUid) throw new Error('Account changed');
  const response = await fetcher(`${base}/api/teacher/projections/refresh`, {
    method: 'POST',
    headers: {
      Authorization: `Bearer ${identity.token}`,
      'Content-Type': 'application/json',
    },
    body: '{}',
  });
  if (!response.ok) {
    const detail = await readErrorDetail(response, `Projection refresh failed (${response.status})`);
    throw new StudentApiError(response.status, detail);
  }
  return await response.json();
}

export interface QueuedStudentCommand {
  id: string;
  uid: string;
  path: string;
  method: 'POST' | 'PUT';
  payload: Record<string, unknown>;
  createdAt: number;
}

const commandQueueKey = (uid: string) => `ielts_student_cmd_queue_${uid}`;

export function readStudentCommandQueue(uid: string, storage: Pick<Storage, 'getItem'> | null = typeof localStorage !== 'undefined' ? localStorage : null): QueuedStudentCommand[] {
  if (!uid || !storage) return [];
  try {
    const raw = JSON.parse(storage.getItem(commandQueueKey(uid)) || '[]');
    if (!Array.isArray(raw)) return [];
    return raw.filter((item): item is QueuedStudentCommand =>
      Boolean(item && typeof item === 'object' && item.uid === uid && typeof item.id === 'string' &&
        typeof item.path === 'string' && /^\/api\/student\/[A-Za-z0-9_.:/-]+$/.test(item.path) &&
        (item.method === 'POST' || item.method === 'PUT') && item.payload && typeof item.payload === 'object'));
  } catch {
    return [];
  }
}

export function writeStudentCommandQueue(
  uid: string,
  entries: QueuedStudentCommand[],
  storage: Pick<Storage, 'setItem' | 'removeItem'> | null = typeof localStorage !== 'undefined' ? localStorage : null,
): boolean {
  if (!uid || !storage) return false;
  try {
    const own = entries.filter(item => item.uid === uid).slice(-50);
    if (!own.length) storage.removeItem(commandQueueKey(uid));
    else storage.setItem(commandQueueKey(uid), JSON.stringify(own));
    return true;
  } catch {
    return false;
  }
}

export function enqueueStudentCommand(
  uid: string,
  entry: Omit<QueuedStudentCommand, 'uid' | 'createdAt'>,
  storage: Pick<Storage, 'getItem' | 'setItem' | 'removeItem'> | null = typeof localStorage !== 'undefined' ? localStorage : null,
): boolean {
  const existing = readStudentCommandQueue(uid, storage);
  if (existing.some(item => item.id === entry.id)) return true;
  return writeStudentCommandQueue(uid, [...existing, { ...entry, uid, createdAt: Date.now() }], storage);
}

export function removeStudentCommand(
  uid: string,
  commandId: string,
  storage: Pick<Storage, 'getItem' | 'setItem' | 'removeItem'> | null = typeof localStorage !== 'undefined' ? localStorage : null,
): void {
  const existing = readStudentCommandQueue(uid, storage);
  const next = existing.filter(item => item.id !== commandId);
  if (next.length !== existing.length) writeStudentCommandQueue(uid, next, storage);
}

export async function flushStudentCommandQueue(
  expectedUid: string,
  getIdentity: () => Promise<{uid: string; token: string}>,
  currentUid: () => string | null,
  fetcher: typeof fetch = fetch,
  base = '',
  storage: Pick<Storage, 'getItem' | 'setItem' | 'removeItem'> | null = typeof localStorage !== 'undefined' ? localStorage : null,
): Promise<{ flushed: number; remaining: number }> {
  if (!expectedUid || currentUid() !== expectedUid) return { flushed: 0, remaining: 0 };
  const queue = readStudentCommandQueue(expectedUid, storage);
  let flushed = 0;
  for (const item of queue) {
    if (currentUid() !== expectedUid) break;
    try {
      await studentRequest(expectedUid, getIdentity, currentUid, item.path, item.method, item.payload, fetcher, base);
      removeStudentCommand(expectedUid, item.id, storage);
      flushed += 1;
    } catch (error) {
      if (error instanceof StudentApiError && (error.status === 409 || error.status === 403 || error.status === 404 || error.status === 422)) {
        // Terminal rejection or already-committed duplicate (non-retryable); drop so later commands aren't head-of-line blocked.
        removeStudentCommand(expectedUid, item.id, storage);
        continue;
      }
      // Network/5xx/401: preserve order and retry on next reconnect/focus.
      break;
    }
  }
  return { flushed, remaining: readStudentCommandQueue(expectedUid, storage).length };
}
