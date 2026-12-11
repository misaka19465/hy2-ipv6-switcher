#!/usr/bin/env python3
"""安装 Alpine/OpenRC 运行文件；--destdir 仅用于检查安装目录布局。"""

import argparse
import grp
import os
from pathlib import Path
import pwd
import shutil
import subprocess
import sys


PROJECT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT))

from i18n import _


MODULES = ('admin.py', 'config.py', 'generate.py', 'i18n.py', 'pool.py', 'server.py', 'store.py')


def install_files(destination):
    """复制运行代码与服务模板；保留所有现有配置、数据库和服务状态。"""
    runtime = destination / 'usr/local/lib/hy2-ipalloc'
    runtime.mkdir(parents=True, exist_ok=True)
    for name in MODULES:
        target = runtime / name
        shutil.copyfile(PROJECT / name, target)
        target.chmod(0o644)
    for source in (PROJECT / 'locales').rglob('*.mo'):
        target = runtime / source.relative_to(PROJECT)
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, target)
        target.chmod(0o644)
    files = (
        ('deploy/openrc/hysteria-ip-pool.init', 'etc/init.d/hysteria-ip-pool', 0o755),
        ('deploy/openrc/hysteria-ipalloc.init', 'etc/init.d/hysteria-ipalloc', 0o755),
        ('deploy/hy2-ipalloc-admin', 'usr/local/sbin/hy2-ipalloc-admin', 0o755),
        ('deploy/hysteria-ipalloc.logrotate', 'etc/logrotate.d/hysteria-ipalloc', 0o644),
    )
    for source, relative, mode in files:
        target = destination / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(PROJECT / source, target)
        target.chmod(mode)


def main():
    """检查目标环境并安装；不启用、重启服务，也不写入站点配置。"""
    parser = argparse.ArgumentParser(description=_('Install runtime files for Alpine Linux and OpenRC.'))
    parser.add_argument('--destdir', type=Path, help=_('Stage files in an empty directory without changing the host.'))
    args = parser.parse_args()
    if args.destdir is not None:
        # NOTE: 暂存目标必须为空，防止将真实系统路径误作测试目录。
        if args.destdir.exists() and (not args.destdir.is_dir() or any(args.destdir.iterdir())):
            parser.error(_('The staging directory must be empty.'))
        install_files(args.destdir.resolve())
    else:
        if os.geteuid() != 0:
            parser.error(_('Installation requires root; use --destdir for a local preview.'))
        if not Path('/etc/alpine-release').is_file() or not Path('/sbin/openrc-run').is_file():
            parser.error(_('System installation supports Alpine Linux with OpenRC.'))
        for command in ('addgroup', 'adduser', 'ip', 'curl', 'rc-service', 'logrotate'):
            if shutil.which(command) is None:
                parser.error(_('Missing command: {command}. Install the documented system dependencies.').format(command=command))
        subprocess.run(['/usr/bin/python3', '-c', 'import aiohttp, yaml'], check=True)
        try:
            grp.getgrnam('hy2-ipalloc')
        except KeyError:
            subprocess.run(['addgroup', '-S', 'hy2-ipalloc'], check=True)
        try:
            pwd.getpwnam('hy2-ipalloc')
        except KeyError:
            subprocess.run(['adduser', '-S', '-D', '-H', '-h', '/var/lib/hysteria-ipalloc',
                            '-s', '/sbin/nologin', '-G', 'hy2-ipalloc', 'hy2-ipalloc'], check=True)
        install_files(Path('/'))
    print(_('Runtime files installed. Continue with docs/deployment.md to configure and start services.'))


if __name__ == '__main__':
    main()
