// Windows x64 release pinned by astral-sh/uv@0.12.9 crates/uv-python/download-metadata.json.
// No pip bootstrap scripts, global installations, environment activation or third-party JS.
'use strict';
const fs = require('node:fs');
const path = require('node:path');
const crypto = require('node:crypto');
const { spawnSync } = require('node:child_process');
const release = Object.freeze({
  url: 'https://github.com/astral-sh/python-build-standalone/releases/download/20260901/cpython-3.13.15%2B20260901-x86_64-pc-windows-msvc-install_only_stripped.tar.gz',
  sha256: '63d263ab0162f34a241a56dc5b283c22d6e131f5516117e6a921350c69ba7d4f',
  bytes: 21936514,
  // Sorted SHA256(file) + two spaces + UTF-8 archive-relative name + LF, under python/.
  tree: '9c09258897968835786adf0e4e78a2ed4c89a60bb4ea8d58666dda672e0d29d1',
});
const sha = data => crypto.createHash('sha256').update(data).digest('hex');
function local(dir) {
  if (!/^[a-z]:\\/i.test(dir) || path.resolve(dir).toLowerCase() !== dir.toLowerCase()) throw Error('Perlu folder lokal absolut.');
  for (let p = dir;; p = path.dirname(p)) {
    const s = fs.lstatSync(p, { throwIfNoEntry: false });
    if (s && (s.isSymbolicLink() || (!s.isDirectory() && !s.isFile()) || (s.isFile() && s.nlink !== 1) ||
        fs.realpathSync.native(p).toLowerCase() !== p.toLowerCase())) throw Error('Lokasi runtime dialihkan; tidak digunakan.');
    if (p === path.dirname(p)) break;
  }
  return dir;
}
function storage(project, env) {
  const base = local(env.LOCALAPPDATA || ''), root = local(project);
  const state = local(path.join(base, 'BeasiswaDesktop', 'local-v1'));
  const within = (a, b) => { const rel = path.relative(a, b); return !rel || (!rel.startsWith('..' + path.sep) && rel !== '..' && !path.isAbsolute(rel)); };
  if (within(root, state) || within(state, root)) throw Error('Runtime harus di luar proyek.');
  for (let p = state;; p = path.dirname(p)) {
    if (fs.existsSync(path.join(p, '.git'))) throw Error('Runtime harus di luar repositori.');
    if (p === path.dirname(p)) break;
  }
  return state;
}
function verifyTree(folder) {
  local(folder);
  const manifest = [];
  function visit(dir) {
    for (const ent of fs.readdirSync(dir, { withFileTypes: true })) {
      const full = path.join(dir, ent.name);
      if (ent.isDirectory() && !ent.isSymbolicLink()) visit(full);
      else if (ent.isFile() && fs.lstatSync(full).nlink === 1) {
        const name = path.relative(folder, full).split(path.sep).join('/');
        manifest.push([name, sha(fs.readFileSync(full))]);
      } else throw Error('Link pada CPython privat; tidak dijalankan.');
    }
  }
  visit(folder);
  manifest.sort(([a], [b]) => a < b ? -1 : a > b ? 1 : 0);
  if (sha(manifest.map(([n, h]) => `${h}  ${n}\n`).join('')) !== release.tree) throw Error('Isi CPython privat tidak cocok dengan rilis; tidak dijalankan.');
  return path.join(folder, 'python.exe');
}
async function download(file) {
  // A slow but healthy connection can take over three minutes for this archive.
  // Keep one bounded deadline across redirects and the body, and never log URLs.
  const signal = AbortSignal.timeout(600000);
  try { await receiveArchive(file, signal); }
  catch (err) {
    if (signal.aborted || err.name === 'TimeoutError') throw Error('Batas waktu unduhan CPython terlampaui. Periksa jaringan dan coba lagi.');
    if (err instanceof TypeError) throw Error('Unduhan CPython gagal. Periksa jaringan dan sertifikat TLS.');
    throw err;
  }
}
async function receiveArchive(file, signal) {
  const hosts = new Set(['github.com', 'release-assets.githubusercontent.com', 'objects.githubusercontent.com']);
  let href = release.url;
  for (let hop = 0; hop < 5; hop++) {
    const u = new URL(href);
    if (u.protocol !== 'https:' || !hosts.has(u.hostname) || u.username || u.password || u.port) throw Error('Redirect unduhan tidak diizinkan.');
    const r = await fetch(u, { redirect: 'manual', signal });
    if ([301,302,303,307,308].includes(r.status)) {
      await r.body?.cancel(); href = new URL(r.headers.get('location'), u).href; continue;
    }
    if (r.status !== 200) throw Error(`Unduhan CPython gagal (HTTP ${r.status}).`);
    const fd = fs.openSync(file, 'wx'); let count = 0; const digest = crypto.createHash('sha256');
    try {
      for await (const chunk of r.body) {
        count += chunk.length;
        if (count > release.bytes) throw Error('Ukuran unduhan CPython salah.');
        digest.update(chunk); fs.writeFileSync(fd, chunk);
      }
    } finally { fs.closeSync(fd); }
    if (count !== release.bytes || digest.digest('hex') !== release.sha256) throw Error('SHA-256 unduhan CPython tidak cocok; dibatalkan.');
    return;
  }
  throw Error('Batas redirect unduhan CPython terlampaui.');
}
function installed(project, env) {
  const dest = local(path.join(storage(project, env), 'cpython-' + release.sha256.slice(0,16)));
  return fs.existsSync(dest) ? verifyTree(dest) : null;
}
async function standalone(project, env, doctor) {
  const state = storage(project, env);
  const dest = local(path.join(state, 'cpython-' + release.sha256.slice(0,16)));
  if (fs.existsSync(dest)) return verifyTree(dest);
  if (doctor) throw Error('CPython 3.13.15 x64 belum siap; jalankan npm run setup (doctor tidak memasang).');
  const tar = path.join(local(env.SYSTEMROOT), 'System32', 'tar.exe'); // Windows servicing uses hardlinks.
  local(path.dirname(tar));
  if (!fs.existsSync(tar)) throw Error('Perlu tar.exe bawaan Windows 10/11 atau CPython 3.13.15 x64 lokal.');
  fs.mkdirSync(state, { recursive: true });
  const stage = fs.mkdtempSync(path.join(state, 'py-stage-'));
  try {
    console.error('Mengunduh CPython 3.13.15 x64 terverifikasi...');
    const archive = path.join(stage, 'runtime.tar.gz');
    await download(archive);
    const r = spawnSync(tar, ['-xzf', archive, '-C', stage], { cwd: stage, stdio: 'ignore', timeout: 120000, shell: false,
      env: { SystemRoot: env.SYSTEMROOT, PATH: path.dirname(tar) } });
    if (r.status !== 0) throw Error('Ekstraksi arsip CPython gagal. Periksa ruang dan akses folder lokal.');
    const extracted = path.join(stage, 'python'); verifyTree(extracted);
    try { fs.renameSync(extracted, dest); } catch (err) { if (!fs.existsSync(dest)) throw err; return verifyTree(dest); }
    return path.join(dest, 'python.exe');
  } finally { fs.rmSync(stage, { recursive: true, force: true, maxRetries: 2 }); }
}
module.exports = { standalone, installed, release, download, verifyTree };
