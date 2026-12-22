"""Hand off exactly one newly exported editable project, never a print job."""
import hashlib
import os
from pathlib import Path
import subprocess

import ai_bridge
import recovery
import slicer
import storage


def _signed_studio(exe):
    """Check the Windows publisher using only a fixed command, no user script text."""
    if os.name != 'nt':
        return False
    shell = Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
    # No interpolation of the executable or project path in the command.
    check = (
        "$ErrorActionPreference='Stop'; "
        "$s=Get-AuthenticodeSignature -LiteralPath $env:PBS_STUDIO_CHECK; "
        "if($s.Status -ne 'Valid'){exit 1}; "
        "$cn=$s.SignerCertificate.GetNameInfo('SimpleName',$false); "
        "if($cn -notin @('Shanghai Lunkuo Technology Co., Ltd',"
        "'Shanghai Lunkuo Technology Co., Ltd.','Bambu Lab','Bambu Lab Ltd.')){exit 1}; "
        "if((Get-Item -LiteralPath $env:PBS_STUDIO_CHECK).VersionInfo.ProductName "
        "-notin @('BambuStudio','Bambu Studio')){exit 1}; exit 0"
    )
    proc = subprocess.run(
        [str(shell), '-NoLogo', '-NoProfile', '-NonInteractive', '-Command', check],
        env=dict(SystemRoot=os.environ['SystemRoot'], PATH=os.environ['SystemRoot']+r'\System32',
                 PSModulePath=str(shell.parent/'Modules'), PBS_STUDIO_CHECK=str(exe)), cwd=shell.parent,
        stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        creationflags=subprocess.CREATE_NO_WINDOW, timeout=12, shell=False)
    return proc.returncode == 0


def _project(result, root, plates):
    # Only trust the writer's own names, count and digest, never an input
    # path, lastOutput, a file association or a partial previous export.
    if result.get('mode') != 'project' or not plates or len(result['stats']) != plates:
        raise ValueError
    folder = ai_bridge._local(result['path'])
    if folder.parent != ai_bridge._local(str(root)):
        raise ValueError
    first = None
    for stat in result['stats']:
        name, = stat['files']
        if (stat.get('sliced') is not False or not isinstance(name,str)
                or Path(name).name != name or not name.lower().endswith('.3mf')
                or '.gcode' in name.lower()):
            raise ValueError
        path = folder / name
        if path.resolve(strict=True) != path or not path.is_file():
            raise ValueError
        if first is None:
            with path.open('rb') as f:
                if hashlib.file_digest(f,'sha256').hexdigest() != stat.get('projectSha256'):
                    raise ValueError
            first = path
    return first


def after_export(app, enabled):
    """Opening is best effort. Never report a successful export as failed."""
    if enabled is not True or os.environ.get('PBS_NO_STUDIO_OPEN') == '1':
        return dict(status='skipped',message='已保存工程。本次不自动打开 Bambu Studio。')
    try:
        studio = app.pref.get('studio')
        if not studio or Path(studio).name.lower() != 'bambu-studio.exe':
            raise ValueError
        exe = ai_bridge._local(studio)
        if exe.name.lower() != 'bambu-studio.exe' or not exe.is_file() or storage.internal(app,exe):
            raise ValueError
    except (OSError, TypeError, ValueError, RuntimeError):
        return dict(status='unavailable',message='工程已保存。请在设置中选择本机 Bambu Studio，或手动打开工程。')
    try:
        if slicer._available_memory() < 2 * 1024**3:
            return dict(status='skipped',message='工程已保存。可用内存不足 2 GiB，请释放内存后再打开。')
        if not _signed_studio(exe):
            return dict(status='unavailable',message='工程已保存。未能核验 Bambu Studio 发布者，请检查本机安装。')
        count = len(app.items)
        path = _project(app.result, app.pref['out'], count)
        recovery._request_open(exe, [path])
    except Exception:
        return dict(status='failed',message='工程已保存，自动打开未完成。请核对文件和 Bambu Studio 安装后手动打开。')
    message = '已请求 Bambu Studio 打开工程。' if count == 1 else (
        f'共 {count} 盘，已请求 Bambu Studio 打开第 1 盘。其余工程在同一目录。')
    return dict(status='requested',message=message,file=path.name,plates=count)
