"""HY2 来源 IP 分配服务的配置与地址计算。"""

from dataclasses import dataclass
import ipaddress
import json
from pathlib import Path
import re


DEFAULT_CONFIG = Path('/etc/hysteria-ipalloc/config.json')


@dataclass(frozen=True)
class Config:
    """认证服务、地址池和持久化存储使用的共同配置。"""

    network: str
    first_address: str
    capacity: int
    password: str
    token: str
    state_dir: Path
    interface: str = 'eth0'
    port: int = 18080

    def __post_init__(self):
        network = ipaddress.IPv6Network(self.network)
        first = ipaddress.IPv6Address(self.first_address)
        if type(self.capacity) is not int or not 1 <= self.capacity <= 65536:
            raise ValueError('capacity must be between 1 and 65536')
        last = first + self.capacity - 1
        if first not in network or last not in network or first == network.network_address:
            raise ValueError('the complete address pool must be inside its network')
        if first.is_multicast or first.is_link_local or first.is_loopback:
            raise ValueError('the pool must use unicast IPv6 addresses')
        if not isinstance(self.password, str) or not 1 <= len(self.password) <= 512:
            raise ValueError('password length must be between 1 and 512')
        if not isinstance(self.token, str) or not re.fullmatch(r'[A-Za-z0-9_-]{32,128}', self.token):
            raise ValueError('the private callback token is invalid')
        if not self.state_dir.is_absolute() or not re.fullmatch(r'[A-Za-z0-9_.:-]{1,15}', self.interface):
            raise ValueError('state_dir or interface is invalid')
        if type(self.port) is not int or not 1024 <= self.port <= 65535:
            raise ValueError('the callback port is invalid')
        object.__setattr__(self, 'network', str(network))
        object.__setattr__(self, 'first_address', str(first))

    @property
    def database(self):
        """返回唯一的 SQLite 映射数据库路径。"""
        return self.state_dir / 'mappings.sqlite3'

    @property
    def auth_path(self):
        """返回仅供本机 HY2 使用的私有认证路径。"""
        return '/auth/' + self.token

    def address(self, slot):
        """将从 1 开始的出口编号转换为固定 IPv6 地址。"""
        if not 1 <= slot <= self.capacity:
            raise ValueError('slot is outside the configured pool')
        return str(ipaddress.IPv6Address(self.first_address) + slot - 1)

    def identity(self, slot):
        """生成认证回调与 HY2 ACL 共同使用的出口标识。"""
        self.address(slot)
        return f'ip{slot:04d}'


def load_config(path=DEFAULT_CONFIG):
    """读取当前版本配置；未知版本必须通过显式迁移处理。"""
    data = json.loads(Path(path).read_text())
    if data.pop('version', None) != 1:
        raise ValueError('unsupported allocator configuration version')
    data['state_dir'] = Path(data['state_dir'])
    return Config(**data)


def source_ip(address):
    """解析 HY2 回调的 IP:port，忽略端口并规范化 IPv4 映射地址。"""
    if not isinstance(address, str) or len(address) > 96:
        raise ValueError('invalid client address')
    if address.startswith('['):
        host, separator, remainder = address[1:].partition(']')
        if not separator or not remainder.startswith(':'):
            raise ValueError('invalid IPv6 client address')
        port = remainder[1:]
    else:
        host, separator, port = address.rpartition(':')
        if not separator or ':' in host:
            raise ValueError('IPv6 client addresses must use brackets')
    if not port.isascii() or not port.isdecimal() or not 1 <= int(port) <= 65535 or '%' in host:
        raise ValueError('invalid client port or address scope')
    parsed = ipaddress.ip_address(host)
    if isinstance(parsed, ipaddress.IPv6Address) and parsed.ipv4_mapped is not None:
        parsed = parsed.ipv4_mapped
    return str(parsed)
