"""分配映射查询、数据库备份和统一密码维护命令。"""

import argparse
from datetime import datetime, timezone
import getpass
import json
import os
from pathlib import Path
import subprocess
import tempfile

from config import DEFAULT_CONFIG, load_config
from store import Store


def main():
    """读取受保护的配置；密码从终端或标准输入读取，避免写入命令行。"""
    parser = argparse.ArgumentParser()
    parser.add_argument('--config', default=str(DEFAULT_CONFIG))
    commands = parser.add_subparsers(dest='command', required=True)
    commands.add_parser('status')
    commands.add_parser('list')
    password = commands.add_parser('set-password')
    password.add_argument('--stdin', action='store_true')
    backup = commands.add_parser('backup')
    backup.add_argument('destination')
    args = parser.parse_args()
    config = load_config(args.config)
    store = Store(config)
    if args.command == 'set-password':
        if os.geteuid() != 0:
            parser.error('password changes require root')
        if args.stdin:
            import sys
            new_password = sys.stdin.readline().rstrip('\r\n')
        else:
            new_password = getpass.getpass('New HY2 password: ')
            if new_password != getpass.getpass('Repeat HY2 password: '):
                parser.error('passwords do not match')
        path = Path(args.config)
        data = json.loads(path.read_text())
        data['password'] = new_password
        metadata = path.stat()
        descriptor, temporary = tempfile.mkstemp(dir=path.parent, prefix='.config.')
        try:
            os.fchown(descriptor, metadata.st_uid, metadata.st_gid)
            os.fchmod(descriptor, metadata.st_mode & 0o777)
            with os.fdopen(descriptor, 'w') as handle:
                json.dump(data, handle, ensure_ascii=False, indent=2)
                handle.write('\n')
                handle.flush()
                os.fsync(handle.fileno())
            load_config(temporary)
            os.replace(temporary, path)
        finally:
            if os.path.exists(temporary):
                os.unlink(temporary)
        subprocess.run(['rc-service', 'hysteria-ipalloc', 'restart'], check=True)
        subprocess.run(['rc-service', 'hysteria', 'restart'], check=True)
        print('HY2 password updated; reconnect clients using the new password.')
    elif args.command == 'backup':
        destination = Path(args.destination)
        descriptor = os.open(destination, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        os.close(descriptor)
        store.backup(destination)
        print(f'Mapping backup saved: {destination}')
    else:
        rows = store.rows()
        if args.command == 'status':
            print(json.dumps({'allocated': len(rows), 'capacity': config.capacity,
                              'first_address': config.first_address,
                              'last_address': config.address(config.capacity),
                              'database': str(config.database)}, ensure_ascii=False, indent=2))
        else:
            print('SOURCE_IP\tOUTBOUND\tIPV6\tLAST_SEEN_UTC')
            for source, slot, _, last_seen in rows:
                timestamp = datetime.fromtimestamp(last_seen, timezone.utc).isoformat()
                print(f'{source}\t{config.identity(slot)}\t{config.address(slot)}\t{timestamp}')


if __name__ == '__main__':
    main()
