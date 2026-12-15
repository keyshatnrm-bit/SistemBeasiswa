'use strict';
const { spawnSync } = require('node:child_process');
const path = require('node:path');

const { standalone, installed } = require('./runtime-standalone.cjs');
const root = path.resolve(__dirname, '..');
const modes = new Map(Object.entries({ setup: 'setup', 'setup-accounts': 'setup-accounts', dev: 'research', start: 'research', demo: 'demo', test: 'tests', doctor: 'doctor' }));
// The research model records the Python patch version, not only major/minor.
const version = '3.13.15';
const probe = ['-I', '-B', '-c', `import json,struct,sys,sysconfig; sys.exit(1) if not (sys.implementation.name=='cpython' and sys.version_info[:3]==(3,13,15) and struct.calcsize('P')==8 and sysconfig.get_platform()=='win-amd64' and sys.version_info.releaselevel=='final' and sys.prefix==sys.base_prefix) else print(json.dumps(sys._base_executable or sys.executable))`];

function environment(source = process.env) {
  // Windows ignores case, but a plain JS object can contain conflicting spellings.
  const env = Object.fromEntries(Object.entries(source).map(([k, v]) => [k.toUpperCase(), v]));
  // Legacy launchers check for presence, even when the value is empty.
  for (const k of ['PYLAUNCHER_ALLOW_INSTALL', 'PYLAUNCHER_ALWAYS_INSTALL', 'PYTHONHOME', 'PYTHONPATH', 'VIRTUAL_ENV']) delete env[k];
  env.PYTHON_MANAGER_AUTOMATIC_INSTALL = '0';
  env.UV_PYTHON_DOWNLOADS = 'never';
  env.PYTHONDONTWRITEBYTECODE = '1';
  return env;
}

function selectPython(run = spawnSync, source = process.env) {
  const exe = discover(run, environment(source));
  if (!exe) throw new Error(`CPython ${version} x64 tidak ditemukan.`);
  return exe;
}

// win32.isAbsolute also accepts drive-relative roots like \Tools. Only use
// fully qualified local paths: never let spawn search the repo or current drive.
function localPath(value) {
  if (typeof value !== 'string' || !/^[a-z]:[\\/]/i.test(value) || /[<>:"|?*\x00-\x1f]/.test(value.slice(2))) return null;
  return path.win32.normalize(value);
}

function searchDirs(value) {
  const dirs = new Map();
  for (const entry of value?.match(/(?:"[^"]*"|[^;"])+/g) ?? []) {
    const dir = localPath(entry.trim().replace(/^"(.*)"$/, '$1'));
    if (!dir) continue;
    const key = path.win32.join(dir, 'python.exe').toLowerCase();
    if (!dirs.has(key)) dirs.set(key, dir);
  }
  return [...dirs.values()];
}

function discover(run, env) {
  const dirs = searchDirs(env.PATH).filter(dir => !/(?:^|\\)(?:\.venv|venv|node_modules)(?:\\|$)/i.test(dir));
  // uv also searches its inherited PATH. Do not pass along implicit cwd entries.
  const probeEnv = { ...env, PATH: dirs.map(dir => dir.includes(';') ? `"${dir}"` : dir).join(';') };
  const opts = { cwd: root, env: probeEnv, encoding: 'utf8', timeout: 15000, windowsHide: true, shell: false };
  const seen = new Set();
  function interpreter(value) {
    const exe = localPath(value);
    // The global WindowsApps python.exe is an execution alias, not a runtime.
    return exe && /\.exe$/i.test(exe) && !/\\WindowsApps\\[^\\]+$/i.test(exe) ? exe : null;
  }
  function inspect(value) {
    const exe = interpreter(value);
    if (!exe || seen.has(exe.toLowerCase())) return null;
    seen.add(exe.toLowerCase());
    const r = run(exe, probe, opts);
    if (r.status !== 0) return null;
    try { return interpreter(JSON.parse(r.stdout)); } catch { return null; }
  }
  for (const dir of dirs) {
    const found = inspect(path.win32.join(dir, 'python.exe'));
    if (found) return found;
  }
  // -0p lists installed runtimes on both generations of py.exe. Unlike a
  // launch request it cannot request an install, even with a manager policy.
  const launchers = new Set();
  for (const dir of [localPath(env.SYSTEMROOT), ...dirs]) {
    if (!dir) continue;
    const py = path.win32.join(dir, 'py.exe');
    if (launchers.has(py.toLowerCase())) continue;
    launchers.add(py.toLowerCase());
    const list = run(py, ['-0p'], opts);
    if (list.status !== 0) continue;
    for (const line of list.stdout.split(/\r?\n/)) {
      const match = /^\s*-\S+\s+(?:\*\s+)?(.+?\.exe)(?:\s+\*)?\s*$/i.exec(line);
      const found = match && inspect(match[1]);
      if (found) return found;
    }
  }
  for (const dir of dirs) {
    const uv = run(path.win32.join(dir, 'uv.exe'), ['python', 'find', '--system', '--no-config', '--no-python-downloads', version], opts);
    const found = uv.status === 0 && inspect(uv.stdout.trim());
    if (found) return found;
  }
  return null;
}

async function runLauncher(args, run = spawnSync, source = process.env) {
  if (args.length !== 1 || !modes.has(args[0])) throw new Error('Perintah tidak dikenal. Gunakan setup, setup-accounts, dev, start, demo, test, atau doctor tanpa argumen tambahan.');
  if (process.platform !== 'win32' || process.arch !== 'x64') throw new Error('Launcher ini memerlukan Windows dan CPython 3.13.15 64-bit.');
  if (Number(process.versions.node.split('.')[0]) < 18) throw new Error('Gunakan Node.js 18 atau lebih baru pada Windows x64.');
  const env = environment(source);
  const cached = installed(root, env);
  const python = cached || (env.BEASISWA_STANDALONE_ONLY !== '1' && discover(run, env)) ||
    await standalone(root, env, args[0] === 'doctor');
  if (args[0] === 'doctor') console.log(`Node ${process.version}; Windows; CPython ${version} 64-bit terdeteksi.`);
  const child = run(python, ['-I', '-B', path.join(__dirname, 'desktop_runtime.py'), modes.get(args[0]), '--npm'],
    { cwd: root, env, stdio: 'inherit', shell: false });
  if (child.error) throw new Error(`Tidak dapat menjalankan Python (${child.error.code || 'gagal memulai'}).`);
  return child.status ?? (child.signal === 'SIGINT' ? 130 : 1);
}

module.exports = { runLauncher, selectPython };
if (require.main === module) {
  runLauncher(process.argv.slice(2)).then(code => { process.exitCode = code; }, err => {
    // Do not print redirect URLs, subprocess output or proxy settings.
    console.error(err.code ? `Gagal memulai runtime (${err.code}).` : err.message);
    process.exitCode = 2;
  });
}
