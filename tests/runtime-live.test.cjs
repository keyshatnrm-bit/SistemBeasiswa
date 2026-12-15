// Opt-in: uses Windows inbox tools, the public release and PyPI; no app data.
'use strict';
const { test } = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const os = require('node:os');
const { spawnSync } = require('node:child_process');
const root = path.join(__dirname, '..');

// Metadata-only diagnostic, independent of the cold test: no wheel downloads or installs.
// PowerShell: $env:BEASISWA_VERIFY_PYPI='1'; node --test tests/runtime-live.test.cjs
// Emit only the checked-in requirement and category, not response bodies or redirects.
test('PyPI publishes a wheel matching each locked SHA-256',
  { skip: process.env.BEASISWA_VERIFY_PYPI !== '1' }, async t => {
    const lines = fs.readFileSync(path.join(root, 'requirements-win-py313.lock'), 'ascii')
      .split(/\r?\n/).filter(line => line && !line.startsWith('#'));
    assert.ok(lines.length > 0, 'Empty lock');
    const failures = [];
    for (const line of lines) {
      const pin = /^([\w.-]+)==([\w.!+-]+) --hash=sha256:([a-f0-9]{64})$/.exec(line);
      assert.ok(pin, 'Unexpected lock format');
      const [, name, version, digest] = pin;
      let issue;
      try {
        const r = await fetch(`https://pypi.org/pypi/${name}/${version}/json`,
          { redirect: 'error', signal: AbortSignal.timeout(10000) });
        if (r.status === 404) issue = 'release not found (HTTP 404)';
        else if (!r.ok) issue = `metadata unavailable (HTTP ${r.status})`;
        else if (!(await r.json()).urls.some(f => f.packagetype === 'bdist_wheel' && f.digests.sha256 === digest))
          issue = 'no published wheel matches the locked SHA-256';
        if (!r.ok) await r.body?.cancel();
      } catch { issue = 'metadata unavailable (network/TLS/response); release existence unknown'; }
      if (issue) failures.push(`${name}==${version}: ${issue}`);
    }
    assert.equal(failures.length, 0, failures.join('\n'));
    t.diagnostic(`${lines.length} locked SHA-256 digests matched published wheel metadata (not an install).`);
  });

test('Node-only cold install, exact native wheels, offline reuse and read-only doctor',
  { skip: process.platform !== 'win32' || process.env.BEASISWA_TEST_DOWNLOAD !== '1', timeout: 900000 }, t => {
    const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'bs live '));
    t.after(() => fs.rmSync(dir, { recursive: true, force: true, maxRetries: 3 }));
    let project = path.join(dir, 'project & test!');
    const scripts = path.join(project, 'scripts');
    fs.mkdirSync(scripts, { recursive: true });
    // Only the runtime implementation under test. No application, DB, old checkout, or venv.
    for (const name of fs.readdirSync(path.join(root, 'scripts')).filter(n =>
      ['npm-launcher.cjs', 'desktop_runtime.py', 'desktop.py'].includes(n) || /^runtime[-_].+\.(cjs|py|json)$/.test(n))) {
      fs.copyFileSync(path.join(root, 'scripts', name), path.join(scripts, name));
    }
    for (const n of ['requirements-win-py313.lock', 'requirements.txt']) fs.copyFileSync(path.join(root, n), path.join(project, n));
    // Keep the actual stdlib-only local/state_for helpers, replace ONLY the application boundary.
    const desktop = path.join(scripts, 'desktop.py');
    const [helpers, application] = fs.readFileSync(desktop, 'utf8').split('# Reviewed, closed');
    assert.ok(application, 'Application boundary not found; do not run the application.');
    assert.match(helpers, /def state_for\(/);
    fs.writeFileSync(desktop, helpers + `\nif __name__ == '__main__':
 import sys, json, platform, sysconfig, importlib.metadata as m
 from sklearn.neural_network import MLPClassifier
 import flask, sqlalchemy, pandas, scipy, numpy, openpyxl, sqlite3, ssl
 assert sys.flags.isolated and sys.flags.dont_write_bytecode
 print(json.dumps(dict(mode=sys.argv[1:], exe=sys.executable, base=sys.base_prefix, version=platform.python_version(), arch=sysconfig.get_platform(), sklearn=m.version('scikit-learn'))))
 raise SystemExit(7)
`);
    const local = path.join(dir, 'user local');
    fs.mkdirSync(local);
    const env = { SystemRoot: process.env.SystemRoot, WINDIR: process.env.WINDIR,
      ComSpec: process.env.ComSpec, TEMP: dir, TMP: dir, PATH: path.dirname(process.execPath),
      USERPROFILE: dir, APPDATA: dir, LOCALAPPDATA: local, BEASISWA_NONINTERACTIVE: '1',
      PYTHON_MANAGER_AUTOMATIC_INSTALL: '1', PIP_TARGET: project, BEASISWA_STANDALONE_ONLY: '1' };
    const launch = name => spawnSync(process.execPath, [path.join(project, 'scripts', 'npm-launcher.cjs'), name],
      { cwd: dir, env, encoding: 'utf8', timeout: 800000 });
    let r = launch('doctor');
    assert.equal(r.status, 2); assert.deepEqual(fs.readdirSync(local), []);
    r = launch('dev'); assert.equal(r.status, 7, r.stderr + r.stdout);
    const last = r => JSON.parse(r.stdout.trim().split(/\r?\n/).at(-1));
    const first = last(r);
    assert.deepEqual(first.mode, ['research']); assert.equal(first.version, '3.13.15');
    assert.equal(first.arch, 'win-amd64'); assert.equal(first.sklearn, '1.8.0');
    assert.ok(first.exe.startsWith(local + path.sep) && first.base.startsWith(local + path.sep));
    assert.deepEqual(fs.readdirSync(project).sort(), ['requirements-win-py313.lock', 'requirements.txt', 'scripts']);
    // The real 'test' dispatcher runs pytest in an allowlisted copy, not desktop.py.
    for (const suite of ['tests', 'database/tests']) fs.mkdirSync(path.join(project, suite), { recursive: true });
    fs.writeFileSync(path.join(project, 'tests/test_runtime.py'),
      'import os, sys, pathlib\ndef test_runtime():\n assert pathlib.Path(sys.executable) == pathlib.Path(os.environ["EXPECTED_VENV"])\n');
    fs.writeFileSync(path.join(project, 'database/tests/test_fixture.py'), 'def test_fixture(): assert True\n');
    const moved = path.join(dir, 'moved checkout!'); fs.renameSync(project, moved); project = moved;
    env.EXPECTED_VENV = first.exe;
    env.HTTPS_PROXY = 'http://127.0.0.1:1'; env.HTTP_PROXY = env.HTTPS_PROXY;
    r = launch('test'); assert.equal(r.status, 0, r.stderr + r.stdout); assert.match(r.stdout, /2 passed/);
    for (const [name, mode] of [['demo','demo'], ['doctor','doctor']]) {
      r = launch(name); assert.equal(r.status, 7, r.stderr + r.stdout);
      assert.deepEqual(last(r).mode, [mode]); assert.equal(last(r).exe, first.exe);
    }
  });
