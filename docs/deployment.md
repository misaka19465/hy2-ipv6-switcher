# Alpine Linux / OpenRC 部署

本说明沿用现有部署的服务名、系统路径、版本 1 JSON 配置及版本 1 SQLite 数据库。项目文件夹改名不影响运行目录。以下步骤用于已安装 Hysteria 2.14+ v2 和 OpenRC 的服务器，以 root 执行；先完成 README 的私有配置及文件生成。

## 1. 安装运行依赖及程序

服务器依赖由 Alpine 软件仓库维护，不需要在系统 Python 中使用 pip：

```sh
apk add python3 py3-aiohttp py3-yaml iproute2 curl logrotate
```

Python 包版本应满足 `requirements.txt`；原部署验证过 aiohttp 3.13.5、PyYAML 6.0.3。若所用 Alpine 分支版本不足，应先选择提供这些版本的受维护系统环境。

第 3 步运行安装脚本时，会创建受限的 `hy2-ipalloc` 服务用户及同名组，安装以下文件。它不启用服务，也不替换站点配置、地址池配置或现有数据库。

| 安装路径 | 用途 |
| --- | --- |
| `/usr/local/lib/hy2-ipalloc/` | Python 运行代码与命令行消息目录 |
| `/usr/local/sbin/hy2-ipalloc-admin` | 管理命令入口 |
| `/etc/init.d/hysteria-ip-pool` | 启动网络接口 IPv6 地址池 |
| `/etc/init.d/hysteria-ipalloc` | 运行回环认证服务 |
| `/etc/logrotate.d/hysteria-ipalloc` | 日志轮转 |

本地 `--destdir` 模式只复制这些运行文件到空目录，不创建系统用户，不修改宿主系统。

## 2. 保存旧实例

已有分配器实例应先查询状态，并在线备份数据库：

```sh
hy2-ipalloc-admin status
hy2-ipalloc-admin backup /root/hy2-mappings-before-update.sqlite3
```

同时将原来的 `/etc/hysteria-ipalloc/config.json`、`/etc/hysteria/config.yaml`、`/etc/hysteria/ipalloc-rules.yaml` 保存到权限受限的备份目录。数据库备份文件名必须不存在；不要仅复制正在运行的 `.sqlite3` 文件而遗漏 WAL。

首次接入本工具时，备份原 HY2 配置即可。已有路由不能由生成器直接覆盖，已有映射不能通过删除数据库重新分配。

## 3. 安装配置

先在维护窗口停止现有 HY2；如果认证服务已运行，也一并停止。然后安装程序，并使用 README 生成的同一组文件同步安装配置：

```sh
python3 scripts/install_openrc.py

install -d -o root -g hy2-ipalloc -m 0750 /etc/hysteria-ipalloc
install -d -o hy2-ipalloc -g hy2-ipalloc -m 0750 /var/lib/hysteria-ipalloc
mkdir -p /etc/hysteria

install -o root -g hy2-ipalloc -m 0640 local/config.json /etc/hysteria-ipalloc/config.json
install -o root -g root -m 0600 local/generated/config.yaml /etc/hysteria/config.yaml
install -o root -g root -m 0600 local/generated/ipalloc-rules.yaml /etc/hysteria/ipalloc-rules.yaml
```

以上 HY2 文件权限适用于 HY2 以 root 运行的部署；若现有服务使用其他用户，应沿用该服务的只读组授权，使其能读取配置及 TLS 证书。分配器使用 `hy2-ipalloc:hy2-ipalloc`，需读配置、写状态目录。

OpenRC 模板默认读取 `/etc/hysteria-ipalloc/config.json`、使用 `/var/lib/hysteria-ipalloc`。需要自定义状态目录时，必须同步调整服务的 `directory` 与 `start_pre` 路径及权限。回调端口从 JSON 配置读取。

在 `/etc/conf.d/hysteria` 中保留现有设置，并在已有依赖列表中加入分配器，例如：

```sh
rc_need="${rc_need} hysteria-ipalloc"
```

此配置确保单独启动 HY2 时也先启动地址池和认证服务。OpenRC 的 `rc_need` 配置方式见[上游手册](https://github.com/OpenRC/openrc/blob/master/man/openrc-run.8)。启动顺序为 `networking → hysteria-ip-pool → hysteria-ipalloc → hysteria`。

## 4. 校验和启动

先校验 HY2 能加载最终配置和 ACL，输出应分别选择 `ip0001`、`reject` 和 `reject`：

```sh
hysteria acl test -c /etc/hysteria/config.yaml --auth ip0001 --no-resolve example.com:443
hysteria acl test -c /etc/hysteria/config.yaml --auth unknown --no-resolve example.com:443
hysteria acl test -c /etc/hysteria/config.yaml --auth ip0001 127.0.0.1:18080
```

最后一条命令中的端口应与实际 `port` 一致。然后加入开机启动并依次启动：

```sh
rc-update add hysteria-ip-pool default
rc-update add hysteria-ipalloc default
rc-update add hysteria default

rc-service hysteria-ip-pool start
rc-service hysteria-ipalloc start
rc-service hysteria start

curl --fail http://127.0.0.1:18080/health
hy2-ipalloc-admin status
```

健康检查端口同样使用实际 `port`。认证服务仅监听回环地址，私有回调路径包含独立令牌；不要通过反向代理对外发布该服务。生成的 ACL 拒绝代理用户访问该回环端口，未知出口编号也会被拒绝。

通过两个不同来源公网 IP 连接 HY2，分别确认 TCP 与 UDP 的实际 IPv6 出口；重连、重启认证服务和服务器后复查映射。单元测试和 `acl test` 不验证供应商是否真的路由了池地址，实际网络验证应在目标服务器完成。

## 5. 更新、扩容与回退

更新前先保存配置及在线数据库备份。在维护窗口停止 HY2 和认证服务后安装代码；保持版本 1 配置和数据库原位，再按上面的顺序启动。数据库 WAL 文件由服务用户创建，不要以 root 手动运行认证服务后留下不可写的文件。

扩容必须同时修改 `capacity`、接口地址池、HY2 出口列表和 ACL。可将旧 HY2 配置备份中的站点/TLS 配置作为生成器基础，避免把工具已生成的路由再次输入生成器。应用更新后的地址池并重新校验路由后再启动 HY2。缩容不得小于任何已使用槽位；更改 `network` 或 `first_address` 会被现有数据库拒绝，需要另行迁移。

回退配置和数据库必须来自同一地址池、同一映射时间点；停止 HY2 和认证服务后恢复，并确认数据库及其目录由服务用户拥有。服务器既有的 HY2 更新、证书续期及重启计划属于各站点运维设置，本项目的安装脚本不会创建这些计划。
