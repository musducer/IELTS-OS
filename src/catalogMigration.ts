/** Read authoritative legacy data in one transaction; never replace an existing exam. */
export async function migrateCatalogTransaction(
  transaction: any, workspaceRef: any, examRef: (id: string) => any, assertCurrent: () => void,
): Promise<void> {
  assertCurrent();
  const workspace = await transaction.get(workspaceRef);
  assertCurrent();
  if (!workspace.exists()) throw new Error('WORKSPACE_MISSING');
  const data = workspace.data();
  if (data.quizCatalogMigrated === true) return;
  if (!Array.isArray(data.students)) throw new Error('WORKSPACE_INVALID');
  const legacy = Array.isArray(data.quizzes) ? data.quizzes : [];
  if (legacy.length > 400) throw new Error('CATALOG_REQUIRES_OFFLINE_MIGRATION');
  const ids = legacy.map((quiz: any) => String(quiz?.id || ''));
  if (ids.some((id: string) => !id || id.includes('/')) || new Set(ids).size !== ids.length)
    throw new Error('LEGACY_CATALOG_INVALID');
  const refs = ids.map(examRef);
  const existing = await Promise.all(refs.map((ref: any) => transaction.get(ref)));
  assertCurrent();
  legacy.forEach((quiz: any, index: number) => {
    if (!existing[index].exists()) transaction.set(refs[index], JSON.parse(JSON.stringify(quiz)));
  });
  // The old blob remains available for recovery; it is never cleared by migration.
  transaction.update(workspaceRef, {quizCatalogMigrated: true});
}
