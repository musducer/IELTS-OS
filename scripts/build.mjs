import { spawnSync } from 'node:child_process';
import { existsSync } from 'node:fs';
import { resolve } from 'node:path';
import { createRequire } from 'node:module';
const require = createRequire(import.meta.url);
const candidates = [process.env.PYTHON, resolve('.venv/Scripts/python.exe'), resolve('.venv/bin/python'), 'python3', 'python'].filter(Boolean);
const python = candidates.find(candidate => {
  if (candidate.includes('/') || candidate.includes('\\')) {
    if (!existsSync(candidate)) return false;
  }
  return spawnSync(candidate, ['--version'], { stdio: 'ignore', windowsHide: true }).status === 0;
});
if (!python) throw new Error('Python interpreter unavailable. Install Python or set PYTHON to its executable.');
function run(command, args) {
  const result = spawnSync(command, args, { stdio: 'inherit', windowsHide: true });
  if (result.error || result.status !== 0) process.exit(result.status || 1);
}
run(python, ['compile_app.py']);
run(process.execPath, [require.resolve('typescript/bin/tsc'), '-b']);
const { build } = await import('vite');
await build();
