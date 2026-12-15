"""Local private-file checks shared by the launcher and research payload."""
import json
import os
from pathlib import Path
import stat
import subprocess

from scripts.desktop import local


def _windows():
    # Resolve OS tools via the Windows API, not via PATH, user env, cmd.exe or profiles.
    import ctypes
    buf = ctypes.create_unicode_buffer(32768)
    if not ctypes.windll.kernel32.GetSystemDirectoryW(buf,len(buf)):
        raise ValueError('Pemeriksaan ACL privat gagal.')
    return Path(buf.value)


def _powershell(command, paths=()):
    exe = _windows()/'WindowsPowerShell/v1.0/powershell.exe'
    try:
        result = subprocess.run([str(exe),'-NoProfile','-NonInteractive','-Command',command],
            env=dict(os.environ, RESEARCH_PATHS=json.dumps([str(p) for p in paths])),
            stdin=subprocess.DEVNULL, capture_output=True, timeout=30)
    except (OSError, subprocess.SubprocessError):
        raise ValueError('Pemeriksaan ACL gagal. Periksa Windows PowerShell dan ACL privat.') from None
    if result.returncode != 0:
        raise ValueError('ACL privat tidak cocok. Batasi akses ke pengguna, SYSTEM dan administrator.')
    return result.stdout.strip()


def private_acl(*paths):
    """All paths must be accessible ONLY to this SID, local admins and SYSTEM."""
    for path in paths:
        local(path).stat()
    if os.name != 'nt':
        raise ValueError('Profil produksi hanya tersedia di Windows.')
    _powershell(r"""
$ErrorActionPreference='Stop'
$sid=[System.Security.Principal.SecurityIdentifier]; $me=[System.Security.Principal.WindowsIdentity]::GetCurrent().User.Value
# OWNER RIGHTS resolves to the verified owner; it is not a broad principal.
$allowed=@($me,'S-1-5-18','S-1-5-32-544')
foreach($p in (ConvertFrom-Json $env:RESEARCH_PATHS)) {
  $a=Get-Acl -LiteralPath $p
  if($allowed -notcontains $a.GetOwner($sid).Value){exit 2}
  $rules=@($a.GetAccessRules($true,$true,$sid))
  if(!$rules.Count){exit 3}
  foreach($r in $rules){if($r.AccessControlType -eq 'Allow' -and $r.IdentityReference.Value -ne 'S-1-3-4' -and $allowed -notcontains $r.IdentityReference.Value){exit 4}}
}
""",paths)


def read_small(path, maximum=2**20):
    path = local(path)
    st = path.lstat()
    if not stat.S_ISREG(st.st_mode) or st.st_nlink != 1:
        raise ValueError('Berkas biasa tunggal diperlukan.')
    with path.open('rb') as stream:
        actual = os.fstat(stream.fileno())
        if not os.path.samestat(st, actual) or actual.st_nlink != 1:
            raise ValueError('Berkas privat berubah selama pemeriksaan.')
        data = stream.read(maximum + 1)
    if len(data) > maximum:
        raise ValueError('Berkas melebihi batas.')
    return data
