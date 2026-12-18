import { spawn } from 'node:child_process';
import { existsSync } from 'node:fs';
import { setTimeout as delay } from 'node:timers/promises';

const children = [];
const windows = process.platform === 'win32';
const python = windows ? '.venv/Scripts/python.exe' : '.venv/bin/python';
const demo = process.argv.includes('--demo');
const base = 'http://127.0.0.1:8000/api/v1';
let closing = false;

function stop(code) {
  if (closing) return;
  closing = true;
  process.exitCode = code;
  for (const child of children) {
    if (child.exitCode === null) child.kill('SIGTERM');
  }
}

function start(command, args, options = {}) {
  const child = spawn(command, args, {stdio: 'inherit', ...options});
  child.on('error', error => { console.error(error.message); stop(1); });
  child.on('exit', code => stop(code ?? 1));
  children.push(child);
}

process.on('SIGINT', () => stop(0));
process.on('SIGTERM', () => stop(0));

if (!demo) {
  if (!existsSync(python)) {
    console.error('Create .venv first. See README.md for setup, or use npm run dev:demo.');
    process.exit(1);
  }
  start(python, ['-m', 'uvicorn', 'services.api.main:app', '--host', '127.0.0.1',
    '--port', '8000', '--no-proxy-headers']);
  let ready = false;
  for (let i = 0; i < 120 && !closing; i++) {
    try {
      const response = await fetch(base + '/health', {signal: AbortSignal.timeout(500)});
      if (response.ok && (await response.json()).checkout_lab) { ready = true; break; }
    } catch { /* API is starting */ }
    await delay(250);
  }
  if (!ready && !closing) {
    console.error('API startup timed out. Check the server output and port 8000.');
    stop(1);
  }
}

if (!closing) {
  start(process.execPath, ['../../node_modules/next/dist/bin/next', 'dev', '--hostname', '127.0.0.1', '--port', '3000'],
    {cwd: 'apps/web', env: {...process.env, ...(demo ? {NEXT_PUBLIC_API_MODE:'demo'} : {})}});
}
