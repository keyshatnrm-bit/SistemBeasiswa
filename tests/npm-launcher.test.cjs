'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const path = require('node:path');
const { selectPython, runLauncher } = require('../scripts/npm-launcher.cjs');

const python = 'C:\\Python with spaces\\python.exe';
const okProbe = { status: 0, stdout: JSON.stringify(python) };
const fail = { status: 1, stdout: '' };
const fs = require('node:fs');
const os = require('node:os');
test('timeout unduhan dilaporkan tanpa URL atau kode DOMException', async t => {
  const { download } = require('../scripts/runtime-standalone.cjs');
  t.mock.method(globalThis, 'fetch', async () => { throw new DOMException('sensitive redirect', 'TimeoutError'); });
  await assert.rejects(download('unused'), { message: 'Batas waktu unduhan CPython terlampaui. Periksa jaringan dan coba lagi.' });
});

function profile(t) {
  const local = fs.mkdtempSync(path.join(os.tmpdir(), 'launcher-unit-'));
  t.after(() => fs.rmSync(local, { recursive: true, force: true }));
  return { LOCALAPPDATA: local, PATH: 'C:\\Tools' };
}

test('mode standalone tidak menjalankan probe Python global atau menulis saat doctor', async t => {
  const env = { ...profile(t), BEASISWA_STANDALONE_ONLY: '1' };
  await assert.rejects(runLauncher(['doctor'], () => assert.fail('probe Python global'), env), /doctor tidak memasang/);
  assert.deepEqual(fs.readdirSync(env.LOCALAPPDATA), []);
});

test('hasil dispatch tidak tergantung cache atau PATH profil Windows yang menjalankan tes', async t => {
  const env = profile(t);
  const status = await runLauncher(['demo'], (exe, args) => {
    if (args.includes('-c')) { assert.equal(exe, 'C:\\Tools\\python.exe'); return okProbe; }
    assert.equal(exe, python); return { status: 7 };
  }, env);
  assert.equal(status, 7);
});

test('penemuan memakai interpreter lokal dari uv bila py dan python tidak cocok', () => {
  const calls = [];
  const found = selectPython((exe, args) => {
    calls.push([exe, args]);
    if (exe === 'C:\\Tools\\uv.exe') return { status: 0, stdout: python + '\r\n' };
    return exe === python ? okProbe : fail;
  }, { Path: 'C:\\Tools' });
  assert.equal(found, python);
  assert.deepEqual(calls.slice(-2)[0], ['C:\\Tools\\uv.exe', ['python', 'find', '--system', '--no-config', '--no-python-downloads', '3.13.15']]);
  assert.equal(calls.at(-1)[0], python);
  assert.ok(calls.at(-1)[1].includes('-c'));
});

test('setiap probe menonaktifkan instalasi modern, legacy, dan unduhan uv tanpa mengubah environment induk', () => {
  const source = Object.freeze({
    Path: 'C:\\Tools', PYTHON_MANAGER_AUTOMATIC_INSTALL: 'yes', Python_Manager_Automatic_Install: '1',
    PyLauncher_Allow_Install: '', pylauncher_always_install: '1', uv_python_downloads: 'automatic',
  });
  const found = selectPython((exe, args, { env }) => {
    const entries = key => Object.entries(env).filter(([k]) => k.toUpperCase() === key).map(([, v]) => v);
    assert.deepEqual(entries('PYTHON_MANAGER_AUTOMATIC_INSTALL'), ['0']);
    assert.deepEqual(entries('PYLAUNCHER_ALLOW_INSTALL'), []);
    assert.deepEqual(entries('PYLAUNCHER_ALWAYS_INSTALL'), []);
    assert.deepEqual(entries('UV_PYTHON_DOWNLOADS'), ['never']);
    if (path.win32.basename(exe) === 'uv.exe') return { status: 0, stdout: python };
    return exe === python ? okProbe : fail;
  }, source);
  assert.equal(found, python);
});

test('mencoba python.exe lokal berikutnya di PATH tanpa shell atau pencarian relatif', () => {
  const first = 'C:\\Old\\python.exe';
  const calls = [];
  const found = selectPython((exe, args, opts) => {
    calls.push(exe);
    assert.equal(opts.shell, false);
    assert.deepEqual(args.slice(0, 3), ['-I', '-B', '-c']);
    return exe === python ? okProbe : fail;
  }, { pAtH: ';.;C:relative;\\rooted;relative;C:\\Users\\Me\\Microsoft\\WindowsApps;C:\\Old;c:/OLD/;"C:\\Python with spaces"' });
  assert.equal(found, python);
  assert.deepEqual(calls, [first, python]);
});

test('launcher modern atau legacy hanya diminta daftar runtime, bukan meluncurkan atau memasang', () => {
  for (const line of [` -V:3.13 *    ${python}`, ` -3.13-64     ${python} *`]) {
    const found = selectPython((exe, args) => {
      if (exe === 'C:\\Windows\\py.exe') {
        assert.deepEqual(args, ['-0p']);
        return { status: 0, stdout: line + '\r\n' };
      }
      if (exe === python && args.includes('-c')) return okProbe;
      return fail;
    }, { SystemRoot: 'C:\\Windows', PATH: 'C:\\Tools' });
    assert.equal(found, python);
  }
});

test('uv tidak mewarisi entri PATH yang akan dicari relatif ke cwd', () => {
  let uvPath;
  selectPython((exe, args, { env }) => {
    if (exe === 'C:\\Tools\\uv.exe') {
      uvPath = env.PATH;
      return { status: 0, stdout: python };
    }
    return exe === python ? okProbe : fail;
  }, { Path: ';.;C:tools;relative;C:\\Tools;"D:\\Apps;Local"' });
  assert.equal(uvPath, 'C:\\Tools;"D:\\Apps;Local"');
});

test('hasil probe atau uv yang bergantung pada drive atau cwd tidak dijalankan', () => {
  const ambiguous = '\\runtime\\python.exe';
  const calls = [];
  assert.throws(() => selectPython(exe => {
    calls.push(exe);
    if (path.win32.basename(exe) === 'uv.exe') return { status: 0, stdout: ambiguous };
    return { status: 0, stdout: JSON.stringify(ambiguous) };
  }, { PATH: 'C:\\Tools' }), /3\.13\.15/);
  assert.ok(!calls.includes(ambiguous));
});

test('tidak mengganti kegagalan deteksi dengan Python sembarang', () => {
  assert.throws(() => selectPython(() => fail, { PATH: 'C:\\Tools' }), /3\.13\.15/);
});

test('setup akun hanya lewat perintah eksplisit dan semua mode meneruskan exit code', async t => {
  const env = profile(t);
  assert.equal(require('../package.json').scripts['setup-accounts'], 'node scripts/npm-launcher.cjs setup-accounts');
  for (const [name, expected] of Object.entries({ setup: 'setup', 'setup-accounts': 'setup-accounts', doctor: 'doctor', dev: 'research', start: 'research', demo: 'demo', test: 'tests' })) {
    let actual;
    const status = await runLauncher([name], (exe, args, opts) => {
      if (args.includes('-c')) return okProbe;
      actual = [exe, args, opts];
      return { status: 7 };
    }, env);
    assert.equal(status, 7);
    assert.equal(actual[0], python);
    assert.ok(actual[1].includes('-I') && actual[1].includes('-B'));
    assert.equal(path.basename(actual[1][2]), 'desktop_runtime.py');
    assert.deepEqual(actual[1].slice(3), [expected, '--npm']);
    assert.equal(actual[2].shell, false);
  }
});

test('setup akun tidak memerlukan atau menerima opsi aktivasi', async t => {
  await assert.rejects(() => runLauncher(['setup-accounts', '--riset-berizin'], () => assert.fail('no child'), profile(t)), /Perintah/);
});

test('mode atau argumen tambahan ditolak sebelum menjalankan subprocess', async () => {
  for (const args of [[], ['toString'], ['start', '--debug'], ['dev', '--riset-berizin'], ['setup-accounts', '--force']]) {
    await assert.rejects(() => runLauncher(args, () => assert.fail('tidak boleh dijalankan')), /Perintah/);
  }
});
