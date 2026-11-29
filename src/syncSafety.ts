/** Membership is independent of field merge. Absence from a stale payload is not deletion. */
export function studentMergeCandidates<T extends { id: string }>(
  server: T[], local: T[], deletedIds: string[],
): T[] {
  const deleted = new Set(deletedIds.map(String));
  const byId = new Map<string, T>();
  for (const item of server || []) if (item?.id && !deleted.has(String(item.id))) byId.set(String(item.id), item);
  for (const item of local || []) if (item?.id && !deleted.has(String(item.id))) byId.set(String(item.id), item);
  return Array.from(byId.values());
}
