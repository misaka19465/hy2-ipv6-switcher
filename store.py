"""持久化来源 IP 与出口槽位的一对一映射。"""

from contextlib import contextmanager
import secrets
import sqlite3
import time


class PoolFull(Exception):
    """地址池已满，新的来源必须拒绝认证。"""


class Store:
    """使用 SQLite 事务保证并发连接不会重复占用出口。"""

    def __init__(self, config):
        self.config = config

    @contextmanager
    def connection(self):
        """为一次操作创建独立连接，避免跨线程共享 SQLite 连接。"""
        connection = sqlite3.connect(self.config.database, timeout=5)
        connection.execute('PRAGMA busy_timeout=5000')
        connection.execute('PRAGMA synchronous=FULL')
        try:
            yield connection
        finally:
            connection.close()

    def initialize(self):
        """创建版本 1 数据库，或验证已有数据库的地址池不变量。"""
        with self.connection() as connection:
            version = connection.execute('PRAGMA user_version').fetchone()[0]
            if version not in (0, 1):
                raise ValueError('unsupported mapping database version')
            if version == 0 and connection.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
            ).fetchone():
                raise ValueError('refusing an unversioned existing database')
            connection.execute('PRAGMA journal_mode=WAL')
            connection.executescript('''
                CREATE TABLE IF NOT EXISTS metadata (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS mappings (
                    source_ip TEXT PRIMARY KEY,
                    slot INTEGER NOT NULL UNIQUE CHECK(slot > 0),
                    created_at INTEGER NOT NULL,
                    last_seen INTEGER NOT NULL
                );
            ''')
            # NOTE: 地址池起点和前缀不可静默修改，否则已有来源会获得不同出口。
            for key in ('network', 'first_address'):
                expected = getattr(self.config, key)
                previous = connection.execute('SELECT value FROM metadata WHERE key=?', (key,)).fetchone()
                if previous is not None and previous[0] != expected:
                    raise ValueError('the existing mapping pool requires an explicit migration')
                connection.execute('INSERT OR IGNORE INTO metadata VALUES (?, ?)', (key, expected))
            highest = connection.execute('SELECT COALESCE(MAX(slot), 0) FROM mappings').fetchone()[0]
            if highest > self.config.capacity:
                raise ValueError('capacity is smaller than an existing allocation')
            connection.execute('PRAGMA user_version=1')
            connection.commit()

    def allocate(self, address):
        """原子获取固定槽位；address 必须已由 source_ip 规范化。"""
        now = int(time.time())
        with self.connection() as connection:
            connection.execute('BEGIN IMMEDIATE')
            existing = connection.execute('SELECT slot FROM mappings WHERE source_ip=?', (address,)).fetchone()
            if existing is not None:
                connection.execute('UPDATE mappings SET last_seen=? WHERE source_ip=?', (now, address))
                connection.commit()
                return existing[0]
            occupied = {row[0] for row in connection.execute('SELECT slot FROM mappings')}
            available = [slot for slot in range(1, self.config.capacity + 1) if slot not in occupied]
            if not available:
                connection.rollback()
                raise PoolFull()
            # NOTE: 在同一写事务中随机选择空闲槽位，保证并发分配既随机又互不冲突。
            slot = secrets.choice(available)
            connection.execute('INSERT INTO mappings VALUES (?, ?, ?, ?)', (address, slot, now, now))
            connection.commit()
            return slot

    def rows(self):
        """返回按出口编号排列的管理视图，不包含认证秘密。"""
        with self.connection() as connection:
            return connection.execute('SELECT source_ip, slot, created_at, last_seen FROM mappings ORDER BY slot').fetchall()

    def backup(self, destination):
        """通过 SQLite 在线备份 API 生成包含 WAL 内容的一致快照。"""
        with self.connection() as source:
            target = sqlite3.connect(destination)
            try:
                source.backup(target)
            finally:
                target.close()
