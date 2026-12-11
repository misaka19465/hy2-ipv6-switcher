"""生成与分配器出口编号保持一致的 HY2 配置和 ACL。"""

import argparse
import copy
import os
from pathlib import Path

import yaml

from config import load_config
from i18n import _


def generate(config, original):
    """保留站点和 TLS 配置，返回按来源分配所需的服务配置与 ACL。"""
    if not isinstance(original, dict):
        raise ValueError(_('The base HY2 configuration must be a YAML mapping.'))
    server = copy.deepcopy(original)
    if server.get('acl') or server.get('outbounds'):
        raise ValueError('existing routing rules require an explicit migration')
    server['auth'] = {'type': 'http', 'http': {'url': f'http://127.0.0.1:{config.port}{config.auth_path}'}}
    server['outbounds'] = [
        {'name': config.identity(slot), 'type': 'direct',
         'direct': {'mode': '64', 'bindIPv6': config.address(slot)}}
        for slot in range(1, config.capacity + 1)
    ]
    server['acl'] = {'rulesFile': '/etc/hysteria/ipalloc-rules.yaml'}
    # NOTE: 阻止已认证代理用户通过数据通道访问分配器，回调仍由 HY2 本机直接发起。
    rules = [{'outbound': 'reject', 'match': f'dst.port == {config.port} && (cidr("127.0.0.0/8") || cidr("::1/128"))'}]
    rules.extend({'outbound': config.identity(slot), 'match': f'auth.id == "{config.identity(slot)}"'}
                 for slot in range(1, config.capacity + 1))
    # NOTE: 未知或未配置的出口编号必须拒绝，避免回退为某个用户的独立出口。
    rules.append({'outbound': 'reject'})
    header = '# NOTE: 来源 IP 分配由 hysteria-ipalloc 管理；密码位于 /etc/hysteria-ipalloc/config.json。\n'
    return header + yaml.safe_dump(server, allow_unicode=True, sort_keys=False), yaml.safe_dump(rules, sort_keys=False)


def main():
    """在新目录中生成待部署文件，不覆盖已有配置或操作运行中的服务。"""
    parser = argparse.ArgumentParser(description=_('Generate HY2 IPv6 outbounds and ACL rules.'))
    parser.add_argument('--config', required=True, help=_('Allocator version 1 JSON configuration.'))
    parser.add_argument('--base', required=True, help=_('Base HY2 YAML configuration without ACL or outbounds.'))
    parser.add_argument('--output-dir', required=True, help=_('New directory for generated files.'))
    args = parser.parse_args()
    try:
        config = load_config(args.config)
        original = yaml.safe_load(Path(args.base).read_text())
        server, rules = generate(config, original)
    except (OSError, ValueError, TypeError, KeyError, AttributeError, yaml.YAMLError):
        # NOTE: 不转印配置解析异常，避免错误片段包含口令、令牌或证书内容。
        parser.error(_('Invalid configuration; check JSON fields, pool bounds, and base YAML routing.'))
    output = Path(args.output_dir)
    try:
        output.mkdir(mode=0o700, parents=True, exist_ok=False)
    except FileExistsError:
        parser.error(_('The output directory already exists; choose a new directory.'))
    for name, content in (('config.yaml', server), ('ipalloc-rules.yaml', rules)):
        # NOTE: HY2 配置带私有回调令牌，不能依赖调用者的默认 umask。
        descriptor = os.open(output / name, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(descriptor, 'w') as handle:
            handle.write(content)
    print(_('Generated config.yaml and ipalloc-rules.yaml in {path}.').format(path=output))


if __name__ == '__main__':
    main()
