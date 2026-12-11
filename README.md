# HY2 IPv6 自动出口分配工具

本项目从本次部署代码整理而来，可独立复制到其他服务器复用。客户端使用统一的 Hysteria 2 口令；新来源公网 IP 首次连接时随机分配一个空闲 IPv6 出口，相同来源始终复用该出口，映射在服务和服务器重启后保留。

“自动切换”发生在**来源公网 IP 改变并重新连接**时。同一来源的多个设备共享映射；已有来源不会按时间轮换，也不会因重连而重新抽取地址。

## 工作方式

- 本机 HTTP 服务校验口令、规范化来源 IP，并从 SQLite 事务中取得唯一出口编号。
- Hysteria 的 `auth.id` ACL 将该编号对应到绑定 IPv6 的原生 `direct` 出口，TCP、UDP 使用同一映射。
- 默认配置示例包含 1024 个 `/128` 地址；容量可配置，池满时拒绝新来源，已有来源继续使用。
- IPv6 目标优先走分配地址，仅有 IPv4 的目标走原有 IPv4 出口。
- 地址池设为非首选地址，供 Hysteria 显式绑定；映射不会自动过期或回收。

需要 Hysteria **2.14.0 或更高的 v2 版本**，其认证标识 ACL 见[官方文档](https://v2.hysteria.network/docs/advanced/ACL/)。出口 `mode: 64` 和 IPv6 绑定见[服务端配置](https://v2.hysteria.network/docs/advanced/Full-Server-Config/)。服务器必须已有可路由、可对外使用的 IPv6 地址段；本工具负责分配地址，不申请或更改供应商路由。

## 项目结构

```text
hy2-ipv6-switcher/
├── config.py              配置版本、地址计算及来源 IP 规范化
├── store.py               SQLite 持久化和并发分配
├── server.py              回环 HTTP 认证服务
├── pool.py                IPv6 地址池管理
├── generate.py            Hysteria 配置和 ACL 生成命令
├── admin.py               查询、备份及口令维护
├── i18n.py                gettext 命令行消息入口
├── requirements.txt       Python 依赖范围
├── examples/              不含真实凭据的配置示例
├── deploy/                OpenRC、管理入口及日志轮转模板
├── scripts/               安装与暂存检查
├── locales/               gettext 简体中文消息目录
├── tests/                 分配、认证和项目复用测试
└── docs/deployment.md      Alpine/OpenRC 部署和已有实例复用
```

## 本地准备与测试

以下命令均在项目根目录执行。使用 Python 3.11 或更高版本；本次本地验证使用 Python 3.14。

```sh
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python -m unittest discover -s tests -v
```

## 生成一套服务器配置

先创建私有工作目录，复制示例：

```sh
umask 077
mkdir -p local
cp examples/config.example.json local/config.json
cp examples/hysteria.example.yaml local/hysteria.yaml
```

编辑 `local/config.json`：

| 字段 | 设置方式 |
| --- | --- |
| `version` | 保持 `1`，与已部署实例的配置及数据库格式一致 |
| `network` | 服务器真实可用的 IPv6 前缀；示例的 `2001:db8::/32` 是文档保留地址 |
| `first_address` | 地址池起点，整个池都必须落在 `network` 内，避开主地址和已占用地址 |
| `capacity` | 默认 `1024`，可配置范围为 `1` 到 `65536` |
| `password` | 客户端使用的统一 HY2 口令，必填 |
| `token` | 独立的随机回调令牌，必填；建议使用下面的命令生成 |
| `interface` | 实际 IPv6 网络接口，例如 `eth0` |
| `port` | 默认 `18080`，仅监听 `127.0.0.1` |
| `state_dir` | OpenRC 部署使用 `/var/lib/hysteria-ipalloc` |

```sh
.venv/bin/python -c 'import secrets; print(secrets.token_urlsafe(32))'
```

在本地编辑器中填写口令和令牌。两个秘密在示例中故意留空，未填写时校验失败。已有部署应使用其原配置，保留现有口令、令牌、地址池起点和状态目录。

编辑 `local/hysteria.yaml`，填入自己的 TLS 证书路径或已有 ACME 配置。也可以使用原来的服务端 YAML 作为基础；生成器保留站点和 TLS 设置，并替换认证部分。基础配置已有 `acl` 或 `outbounds` 时，生成器拒绝覆盖，需先制定路由迁移方案。

```sh
.venv/bin/python generate.py \
  --config local/config.json \
  --base local/hysteria.yaml \
  --output-dir local/generated
```

得到 `local/generated/config.yaml` 和 `local/generated/ipalloc-rules.yaml`。输出目录必须不存在，两个文件权限为 `0600`；生成命令不更改系统网络、配置或服务。生成配置中的 ACL 安装路径为 `/etc/hysteria/ipalloc-rules.yaml`。

按照 [Alpine/OpenRC 部署说明](docs/deployment.md)安装、校验和启动。安装脚本支持先检查文件布局：

```sh
.venv/bin/python scripts/install_openrc.py --destdir local/stage
```

## 管理与持久化

部署后在服务器以 root 执行：

```sh
hy2-ipalloc-admin status
hy2-ipalloc-admin list
hy2-ipalloc-admin backup /root/hy2-mappings-backup.sqlite3
hy2-ipalloc-admin set-password
```

备份目标必须不存在；在线备份会包含 WAL 中已提交的数据。`set-password` 隐藏读取新口令并重启认证服务及 HY2，客户端需要同步修改。修改地址池前缀或起点需要显式迁移，不能直接指向已有数据库。扩容时应同步部署配置、接口地址、HY2 出口和 ACL。

`local/`、生成文件、虚拟环境、数据库、日志和密钥已加入 `.gitignore`。原工作目录中的 SSH 凭据、客户端配置、连接说明和真实服务器验证记录均留在项目之外；复制本项目即可复用源码和模板。

命令行新增消息通过标准库 gettext 管理，提供简体中文目录；可用 `LANGUAGE=zh_CN` 选择中文。修改消息后用系统 gettext 工具更新 `.po`，并运行 `msgfmt locales/zh_CN/LC_MESSAGES/hy2-ipalloc.po -o locales/zh_CN/LC_MESSAGES/hy2-ipalloc.mo`。
