"""通过标准 iproute2 工具管理持久化配置声明的 IPv6 地址池。"""

import argparse
import json
import subprocess
import time

from config import DEFAULT_CONFIG, load_config


def addresses(interface):
    """读取指定接口的 IPv6 地址及 DAD 状态。"""
    result = subprocess.run(['ip', '-j', '-6', 'address', 'show', 'dev', interface],
                            check=True, capture_output=True, text=True)
    return {item['local']: item for link in json.loads(result.stdout) for item in link.get('addr_info', [])}


def apply_pool(config, action):
    """幂等增删声明范围内的 /128 地址，保持接口原有地址不变。"""
    wanted = [config.address(slot) for slot in range(1, config.capacity + 1)]
    current = addresses(config.interface)
    if action == 'up':
        for address in wanted:
            if address in current and current[address]['prefixlen'] != 128:
                raise ValueError('an address in the reserved pool has an incompatible prefix')
        selected = [address for address in wanted if address not in current]
        operation = 'add'
    else:
        selected = [address for address in wanted if address in current and current[address]['prefixlen'] == 128]
        operation = 'del'
    if selected:
        lifetime = ' preferred_lft 0 valid_lft forever' if action == 'up' else ''
        commands = ''.join(f'address {operation} {address}/128 dev {config.interface}{lifetime}\n' for address in selected)
        subprocess.run(['ip', '-6', '-batch', '-'], input=commands, text=True, check=True)
    if action == 'up':
        # NOTE: 池地址只供 HY2 显式绑定，设为非首选可防止系统流量借用某个用户的出口。
        preferred = [address for address in wanted if address in current
                     and current[address].get('preferred_life_time', 0) != 0]
        if preferred:
            commands = ''.join(f'address change {address}/128 dev {config.interface} preferred_lft 0 valid_lft forever\n'
                               for address in preferred)
            subprocess.run(['ip', '-6', '-batch', '-'], input=commands, text=True, check=True)
        deadline = time.monotonic() + 30
        while True:
            current = addresses(config.interface)
            for address in wanted:
                flags = current.get(address, {})
                if flags.get('dadfailed') or 'dadfailed' in flags.get('flags', []):
                    raise RuntimeError('duplicate address detection failed in the reserved pool')
            pending = [address for address in wanted if address not in current or current[address].get('tentative')
                       or 'tentative' in current[address].get('flags', [])]
            if not pending:
                break
            if time.monotonic() >= deadline:
                raise RuntimeError('the IPv6 pool is not ready after duplicate address detection')
            time.sleep(0.2)
    print(f'IPv6 pool {action}: {config.capacity} reserved addresses, {len(selected)} changed')


def main():
    """执行 OpenRC 在网络就绪后调用的地址池操作。"""
    parser = argparse.ArgumentParser()
    parser.add_argument('action', choices=['up', 'down'])
    parser.add_argument('--config', default=str(DEFAULT_CONFIG))
    args = parser.parse_args()
    apply_pool(load_config(args.config), args.action)


if __name__ == '__main__':
    main()
