"""Consent-only, side-by-side portable updates. Never launch downloaded code."""
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import ssl
import stat
import tempfile
import time
import urllib.parse
import urllib.request
import zipfile

CURRENT = 'v0.7.4-beta.1'
REPO = 'lift-897/PBS-R27'
PACKAGE = 'PBS_R27_Beta_x64.zip'
API = 'https://api.github.com/repos/' + REPO
LOCK = API + '/contents/release-lock.json?ref=main'
MAX_ZIP = 768 * 1024**2
MAX_TREE = 3 * 1024**3
TTL = 6 * 3600
REQUIRED = {'update-notes.json', 'runtime/python313.dll', 'runtime/python313._pth',
            'skills/pbs-r27/scripts/pbs.py', 'skills/pbs-r27/scripts/mcp_server.py',
            'PBS R27.exe', 'PBS-Setup.exe', 'runtime/python.exe',
            'app/pbs_update.py', 'app/engine.py', 'skills/pbs-r27/SKILL.md'}
HOSTS = {'api.github.com', 'github.com', 'release-assets.githubusercontent.com',
         'objects.githubusercontent.com'}


class Invalid(ValueError):
    pass


def _require(condition):
    if not condition:
        raise Invalid


def _version(tag):
    m = re.fullmatch(r'v(0|[1-9]\d{0,4})\.(0|[1-9]\d{0,4})\.(0|[1-9]\d{0,4})(?:-beta\.([1-9]\d{0,4}))?', tag, re.ASCII)
    _require(m)
    return tuple(int(n) if n else 100000 for n in m.groups())


def _check_url(url):
    parts = urllib.parse.urlsplit(url)
    _require(parts.scheme == 'https' and parts.netloc in HOSTS and not parts.fragment)


class _Redirect(urllib.request.HTTPRedirectHandler):
    max_redirections = 3

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        _check_url(newurl)
        _require(urllib.parse.urlsplit(req.full_url).hostname != 'api.github.com')
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _get(url, timeout):
    _check_url(url)
    client = urllib.request.build_opener(_Redirect(),
        urllib.request.HTTPSHandler(context=ssl.create_default_context()))
    accept = 'application/vnd.github.raw+json' if '/contents/' in url else '*/*'
    # Public endpoints only. No credentials, local paths, client ID or job data.
    req = urllib.request.Request(url, headers={'User-Agent': 'PBS-R27-Updater', 'Accept': accept})
    return client.open(req, timeout=timeout)


def _bytes(url, limit=65536):
    with _get(url, 4) as response:
        data = response.read(limit+1)
        _require(0 < len(data) <= limit)
        return data


def _identity(data):
    tag, sha = data['tag'], data['sha256']
    _version(tag)
    _require(re.fullmatch('[0-9a-f]{64}', sha))
    return tag, sha


def _asset(release, name):
    matches = [a for a in release['assets'] if a['name'] == name]
    _require(len(matches) == 1 and matches[0]['state'] == 'uploaded')
    a = matches[0]
    _require(type(a['size']) is int and 0 < a['size'] <= MAX_ZIP)
    _require(re.fullmatch(r'sha256:[0-9a-f]{64}', a['digest']))
    return a


def _notes(rows):
    _require(isinstance(rows, list) and 1 <= len(rows) <= 10)
    for row in rows:
        _require(isinstance(row, str) and row.isprintable() and 1 <= len(row) <= 150)
    return rows


def _online():
    pin = json.loads(_bytes(LOCK))
    tag, sha = _identity(pin)
    _require(pin['asset'] == PACKAGE)
    if _version(tag) <= _version(CURRENT):
        return dict(status='current', message='暂未发现更新版本。')
    release = json.loads(_bytes(API+'/releases/tags/'+tag, 256*1024))
    _require(release['tag_name'] == tag and release['immutable'] is True
             and release['draft'] is False and release['published_at']
             and release['html_url'] == f'https://github.com/{REPO}/releases/tag/{tag}')
    package = _asset(release, PACKAGE)
    sums = _asset(release, 'SHA256SUMS.txt')
    _require(package['digest'] == 'sha256:'+sha and sums['size'] <= 65536)
    # Read only a small, versioned text list from the immutable tag. GitHub's
    # HTML, Markdown release body and remote command strings are not used.
    raw = _bytes(API+'/contents/update-notes.json?ref='+tag)
    _require(hashlib.sha256(raw).hexdigest() == pin['notesSha256'])
    info = json.loads(raw)
    _require(info['tag'] == tag)
    return dict(status='available', tag=tag, sha256=sha, size=package['size'],
                notes=_notes(info['notes']), manifest=sums['digest'][7:],
                message='发现新版，可核验后解压到独立目录。不会覆盖旧版或自动运行。')


def _home():
    return Path(os.environ.get('SWPRINT_DATA') or Path(os.environ['LOCALAPPDATA'])/'SWPrintStudio')/'updates'


def _save(path, obj):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(mode='w', dir=path.parent, delete=False, encoding='utf-8') as f:
        json.dump(obj, f, ensure_ascii=False)
    try:
        os.replace(f.name, path)
    finally:
        Path(f.name).unlink(missing_ok=True)


def _read(path):
    if path.stat().st_size > 65536:
        raise Invalid
    return json.loads(path.read_bytes())


def _cached():
    try:
        entry = _read(_home()/'notice.json')
        if entry['current'] != CURRENT or not 0 <= time.time()-entry['checked'] < TTL:
            return None
        if entry['status'] == 'failed':
            if time.time()-entry['checked'] < 120:
                return dict(status='failed', message='上次无法联网检查。可手动重试，当前版本仍可使用。')
            return None
        if entry['status'] == 'current':
            return dict(status='current', message='暂未发现更新版本。')
        tag, sha = _identity(entry)
        _require(entry['status'] == 'available' and _version(tag) > _version(CURRENT)
                 and type(entry['size']) is int and 0 < entry['size'] <= MAX_ZIP)
        return dict(status='available', tag=tag, sha256=sha, notes=_notes(entry['notes']),
                    size=entry['size'], message='发现新版。下载前将重新在线核验。')
    except (OSError, TypeError, KeyError, ValueError):
        return None


def _destination(tag, create=False):
    _require(_version(tag) > _version(CURRENT))
    base = Path(os.environ['LOCALAPPDATA'])/'Programs'/'PBS-R27'
    _require(base.is_absolute() and len(base.drive) == 2)
    if create:
        base.mkdir(parents=True, exist_ok=True)
    _require(base.resolve() == base and not base.is_junction())
    return base/tag


def _extract(archive, dest):
    # Always extract to a newly created private staging directory. No extractall,
    # symlinks, special files, DOS devices, ADS, rooted paths or aliases.
    with zipfile.ZipFile(archive) as z:
        entries = z.infolist()
        _require(0 < len(entries) <= 30000 and sum(i.file_size for i in entries) <= MAX_TREE)
        seen = set()
        for i in entries:
            path = i.filename.split('/')
            _require(len(path) > 1 and path[0] == 'PBS R27' and i.orig_filename == i.filename
                     and '\\' not in i.filename and not i.flag_bits & 1
                     and stat.S_IFMT(i.external_attr >> 16) in (0, stat.S_IFREG)
                     and not i.external_attr & 0x400 and i.file_size <= MAX_ZIP
                     and all(p and p not in ('.','..') and not os.path.isreserved(p)
                             and ':' not in p and not p.endswith((' ','.')) for p in path))
            _require(i.filename.casefold() not in seen)
            seen.add(i.filename.casefold())
        _require(all('PBS R27/'+name in z.NameToInfo for name in REQUIRED))
        for i in entries:
            target = dest / i.filename
            target.parent.mkdir(parents=True, exist_ok=True)
            _require(target.resolve().is_relative_to(dest))
            with z.open(i) as source, target.open('xb') as out:
                shutil.copyfileobj(source, out, 1024*1024)
            if os.name == 'nt' and target.parent == dest/'PBS R27' and target.suffix.lower() == '.exe':
                # Preserve the Internet origin for Windows at the user-facing launch points.
                Path(str(target)+':Zone.Identifier').write_bytes(b'[ZoneTransfer]\r\nZoneId=3\r\n')


def _fingerprints(folder):
    hashes = {}
    for name in REQUIRED:
        f = folder/name
        _require(f.resolve(strict=True) == f and f.is_file())
        with f.open('rb') as stream:
            hashes[name] = hashlib.file_digest(stream, 'sha256').hexdigest()
    return hashes


def _prepare(info):
    tag, sha = _identity(info)
    dest = _destination(tag, create=True)
    if os.path.lexists(dest):
        return dict(status='blocked', message='目标版本目录已存在，已停止以免覆盖。请核对已有安装。')
    url = f'https://github.com/{REPO}/releases/download/{tag}/'
    data = _bytes(url+'SHA256SUMS.txt')
    _require(hashlib.sha256(data).hexdigest() == info['manifest'])
    rows = [r.split() for r in data.decode('utf-8-sig').splitlines()
            if r.split() and r.split()[-1].lstrip('*') == PACKAGE]
    _require(rows == [[sha, PACKAGE]] or rows == [[sha, '*'+PACKAGE]])
    with tempfile.TemporaryDirectory(dir=dest.parent, prefix='.pbs-download-') as tmp:
        tmp = Path(tmp)
        archive = tmp/PACKAGE
        tree = tmp/'verified'
        digest, total = hashlib.sha256(), 0
        with _get(url+PACKAGE, 45) as source, archive.open('xb') as out:
            while chunk := source.read(1024*1024):
                total += len(chunk)
                _require(total <= info['size'])
                digest.update(chunk)
                out.write(chunk)
        _require(total == info['size'] and digest.hexdigest() == sha)
        tree.mkdir()
        _extract(archive, tree)
        folder = tree/'PBS R27'
        _require(_read(folder/'update-notes.json') == dict(tag=tag, notes=info['notes']))
        _save(tree/'.pbs-prepared.json', dict(tag=tag, sha256=sha, files=_fingerprints(folder)))
        _require(not os.path.lexists(dest))
        tree.rename(dest)  # Windows refuses replacement of any existing directory.
    return _prepared(tag, sha)


def _prepared(tag, sha, reveal=False):
    folder = _destination(tag)/'PBS R27'
    _require(folder.resolve(strict=True) == folder)
    receipt = _read(folder.parent/'.pbs-prepared.json')
    _require(_identity(receipt) == (tag, sha) and _fingerprints(folder) == receipt['files'])
    if reveal:
        os.startfile(str(folder), 'explore')
    return dict(status='prepared', tag=tag, sha256=sha, folder=str(folder),
                message='下载和校验已完成。保存任务、关闭旧版后，在新目录打开 PBS-Setup.exe。旧版和 AI 配置已保留。')


def request(data):
    """Data-only response for GUI, Skill and MCP. Cache is never trusted for installs."""
    enabled = False
    try:
        _require(isinstance(data, dict))
        action = data.get('action', 'status')
        _require(action in ('status','check','configure','prepare','reveal'))
        settings = _home()/'settings.json'
        if os.environ.get('PBS_NO_UPDATE_CHECK') == '1':
            return dict(status='disabled', current=CURRENT, enabled=False, message='当前环境已禁用检查更新。')
        if action in ('configure','prepare'):
            _require(data.get('confirmed') is True)
        if action != 'configure':
            enabled = not settings.exists() or _read(settings)['enabled'] is True
        if action == 'configure':
            enabled = data['enabled']
            _require(type(enabled) is bool)
            _save(settings, dict(enabled=enabled))
        if action == 'reveal':
            result = _prepared(*_identity(data), reveal=True)
        elif action in ('status', 'configure') and not enabled:
            result = dict(status='disabled', message='已关闭自动检查，仍可手动检查。')
        elif action == 'prepare':
            tag, sha = _identity(data)
            _require(_version(tag) > _version(CURRENT))
            fresh = _online()
            _require(fresh['status'] == 'available' and _identity(fresh) == (tag, sha))
            result = dict(_prepare(fresh), notes=fresh['notes'], size=fresh['size'])
        else:
            result = _cached() if action != 'check' else None
            if result is None:
                try:
                    result = _online()
                except OSError:
                    result = dict(status='failed', message='暂时无法联网检查，请稍后重试。当前版本可继续使用。')
                result.pop('manifest', None)
                try:
                    _save(_home()/'notice.json', dict(result, current=CURRENT, checked=time.time()))
                except OSError:
                    pass
        if result.get('status') == 'available' and (_destination(result['tag'])/'.pbs-prepared.json').is_file():
            try:
                ready = _prepared(*_identity(result))
                result.update(ready, message='新版目录已准备好。请保存工作后打开目录核对文件并运行 PBS-Setup.exe。')
            except (OSError, ValueError, KeyError, TypeError):
                result = dict(status='blocked', message='新版目录或关键文件已改变，请暂停使用并重新核验。')
        return dict(result, enabled=enabled, current=CURRENT)
    except (Invalid, TypeError, ValueError, KeyError, zipfile.BadZipFile, OverflowError):
        return dict(status='blocked', current=CURRENT, enabled=enabled is True,
                    message='更新信息、不可变发布或文件校验未通过。已停止，保留当前版本。')
    except Exception:
        return dict(status='failed', current=CURRENT, enabled=enabled is True,
                    message='更新未完成。请检查网络、磁盘空间及目录权限后重试，当前版本可继续使用。')
