"""供原版 HY2 调用的本机 HTTP 认证服务。"""

import argparse
import asyncio
import hmac
import logging
import sqlite3

from aiohttp import web

from config import DEFAULT_CONFIG, load_config, source_ip
from store import PoolFull, Store


def create_app(config):
    """创建只接受私有回调路径的应用；认证失败不会分配地址。"""
    store = Store(config)
    store.initialize()

    async def authenticate(request):
        if request.remote != '127.0.0.1':
            raise web.HTTPForbidden()
        try:
            payload = await asyncio.wait_for(request.json(), timeout=3)
        except (ValueError, UnicodeError, asyncio.TimeoutError):
            raise web.HTTPBadRequest() from None
        if not isinstance(payload, dict):
            raise web.HTTPBadRequest()
        password = payload.get('auth')
        if not isinstance(password, str) or len(password) > 512:
            raise web.HTTPBadRequest()
        if not hmac.compare_digest(password.encode(), config.password.encode()):
            return web.json_response({'ok': False, 'id': ''})
        try:
            address = source_ip(payload.get('addr'))
        except ValueError:
            raise web.HTTPBadRequest() from None
        try:
            slot = await asyncio.to_thread(store.allocate, address)
        except PoolFull:
            logging.warning('IPv6 allocation pool is full')
            return web.json_response({'ok': False, 'id': ''})
        except sqlite3.Error:
            logging.exception('Mapping database operation failed')
            raise web.HTTPServiceUnavailable() from None
        return web.json_response({'ok': True, 'id': config.identity(slot)})

    app = web.Application(client_max_size=8192)

    async def database_lifetime(application):
        # NOTE: 保持一个由服务用户创建的 WAL 连接，避免管理查询与认证并发时改变 WAL 文件属主。
        with store.connection() as anchor:
            anchor.execute('SELECT COUNT(*) FROM mappings').fetchone()
            yield

    app.cleanup_ctx.append(database_lifetime)

    async def health(request):
        return web.json_response({'ok': True})

    app.router.add_get('/health', health)
    app.router.add_post(config.auth_path, authenticate)
    return app


def main():
    """启动回环监听；禁止访问日志记录带秘密的回调路径。"""
    parser = argparse.ArgumentParser()
    parser.add_argument('--config', default=str(DEFAULT_CONFIG))
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format='%(asctime)s %(levelname)s %(message)s')
    config = load_config(args.config)
    logging.info('Starting local HY2 authenticator; pool capacity=%d', config.capacity)
    web.run_app(create_app(config), host='127.0.0.1', port=config.port,
                access_log=None, print=None, shutdown_timeout=5)


if __name__ == '__main__':
    main()
