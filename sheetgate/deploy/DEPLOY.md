# 部署到腾讯云 · 一步步教程

本系统是单端口 Python 服务 + SQLite 文件数据库，前端资源都在本地，**不需要**数据库、Redis、对象存储。一台最低配的云服务器就够用。

> 推荐产品：**轻量应用服务器（Lighthouse）**，比 CVM 简单，自带网页终端和防火墙面板，价格也更低。
> 不建议：静态网站托管、云函数 SCF（文件系统不持久，SQLite 数据会丢）。

---

## 0. 先了解要花多少钱、选哪里

| 项目 | 建议 | 说明 |
| --- | --- | --- |
| 服务器 | 轻量应用服务器 2核2G（或 2核4G） | 入门款通常每月几十元，新用户常有活动价，以购买页为准 |
| 地域 | **中国香港**（新手推荐）或 中国大陆 | 大陆地域绑定域名走 80/443 需要 **ICP 备案**（约 1–3 周）；香港地域**免备案**，买完就能用 |
| 系统镜像 | Ubuntu 22.04 LTS 或 24.04 LTS | 自带 Python 3.10/3.12，部署脚本按 Ubuntu 编写 |
| 域名（可选） | 任意域名商购买 | 用于开启 HTTPS；不用域名也能先通过 `http://公网IP` 使用 |

---

## 1. 注册腾讯云账号并实名认证

1. 打开 <https://cloud.tencent.com>，点右上角「登录 / 注册」，用微信扫码注册。
2. 按提示完成 **实名认证**（个人：微信/支付宝/银行卡均可，几分钟通过）。不实名无法购买服务器。

## 2. 购买轻量应用服务器

1. 登录后进入控制台，搜索并打开「**轻量应用服务器**」。
2. 点「**新建**」：
   - **地域**：选「中国香港」（免备案）或离你近的中国大陆地域；
   - **镜像**：选「系统镜像」→ **Ubuntu 22.04 LTS**（或 24.04 LTS）；
   - **实例套餐**：2核2G 及以上即可；
   - **时长**：先买 1 个月试用；
   - **登录方式**：设置 `root` 密码（记下来，后面 SSH 用），或选 SSH 密钥。
3. 付款后等待 1–2 分钟，实例列表里出现你的服务器，记下它的 **公网 IP**。

## 3. 检查防火墙

在轻量应用服务器控制台 → 点进你的服务器 →「**防火墙**」标签：

- 确认已放行 **TCP 22**（SSH）、**TCP 80**（HTTP）、**TCP 443**（HTTPS）；一般默认已放行。
- **不要**放行 8000 端口：程序只监听本机 `127.0.0.1:8000`，对外统一走 Nginx 的 80/443。

## 4. 登录服务器

最简单的方式：在服务器详情页点「**登录**」按钮，会打开浏览器里的网页终端（OrcaTerm），免装软件。

如果想用电脑命令行：在 PowerShell 里执行 `ssh root@你的公网IP`，输入 root 密码。

## 5. 上传程序

在电脑上找到已经打包好的 `sheetgate-deploy.zip`（约 7MB），上传到服务器：

- **网页终端上传（推荐）**：打开 OrcaTerm 后，点左上角「**文件**」→「上传文件」，把 `sheetgate-deploy.zip` 上传到 `/root/` 目录。
- 或者用电脑 PowerShell 直接传（把路径换成本机实际路径）：
  ```powershell
  scp D://sheetgate-deploy.zip root@你的公网IP:/root/
  ```

然后在服务器的终端里解压：

```bash
cd /root
apt update && apt install -y unzip
unzip sheetgate-deploy.zip -d /root/
```

解压后得到 `/root/sheetgate/`（包含 `app.py`、`static/`、`deploy/` 等）。

## 6. 一键部署

在服务器终端执行：

```bash
cd /root/sheetgate/deploy
sudo bash deploy.sh
```

脚本会自动完成：安装 python3-venv / nginx → 复制程序到 `/opt/sheetgate` → 虚拟环境安装 openpyxl（走腾讯云镜像）→ 注册并启动 systemd 服务 `sheetgate`（开机自启、崩溃自动重启）→ 配置 Nginx 把 80 端口转发到 `127.0.0.1:8000` → 健康检查。

看到 `部署完成！浏览器打开： http://你的公网IP/` 就成功了。

## 7. 首次初始化

浏览器打开 `http://你的公网IP/`：

1. 会进入「**初始化系统**」，立即创建管理员账号（用户名默认 `admin`，密码至少 6 位，请设强密码）。
2. 登录后上传表格、选权限列、在线编辑、给成员授权，流程与本机完全一致。

> 初始化接口只在系统没有任何用户时可用；请部署完**马上**完成初始化，不要留空。

## 8. （推荐）绑定域名并开启 HTTPS

公网用 HTTP 会明文传输密码和表格数据，建议正式使用前加上 HTTPS。前提：已有一个域名，并把它解析到服务器公网 IP（A 记录）。

1. 在域名商（如腾讯云 DNSPod）添加一条 **A 记录**：主机记录 `sheet`（或 `@`），记录值 = 服务器公网 IP，等待几分钟生效。
2. 在服务器终端执行（把域名、邮箱换成你的）：
   ```bash
   cd /root/sheetgate/deploy
   sudo bash setup-https.sh sheet.你的域名.com 你的邮箱@example.com
   ```
   脚本会安装 certbot、把 Nginx 的 server_name 改成你的域名、申请 Let's Encrypt 免费证书并开启 443 与 HTTP→HTTPS 跳转，证书自动续期。
3. 之后用 `https://sheet.你的域名.com/` 访问，会话 Cookie 会自动带 `Secure` 标记。

> 如果服务器在**中国大陆**地域：域名走 80/443 前必须完成 **ICP 备案**，否则访问会被拦截、证书申请也会失败。新手建议直接买中国香港地域。

## 9. 日常运维

| 操作 | 命令 / 做法 |
| --- | --- |
| 查看服务状态 | `systemctl status sheetgate` |
| 查看日志 | `journalctl -u sheetgate -f` |
| 重启服务 | `systemctl restart sheetgate` |
| 更新程序 | 重新上传 zip 解压到 `/root/sheetgate` 后再执行一次 `sudo bash deploy.sh`（不会动 `/opt/sheetgate/data` 里的数据） |
| 备份数据 | 全部数据在 `/opt/sheetgate/data/app.db`：`cp /opt/sheetgate/data/app.db /root/app-$(date +%F).db`，建议定期下载到本地或传到对象存储 COS |
| 恢复数据 | 停止服务 `systemctl stop sheetgate` → 用备份文件覆盖 `/opt/sheetgate/data/app.db` → `systemctl start sheetgate` |
| 迁移服务器 | 旧服务器备份 `app.db`，新服务器部署后放入同一路径即可 |

## 10. 常见问题

- **浏览器打不开？** 先在服务器上 `curl -I http://127.0.0.1/` 看 Nginx 是否正常；再检查轻量控制台防火墙是否放行 80/443；最后确认用的是 `http://公网IP`（不是 https，除非已配好证书）。
- **上传大表格报 413？** Nginx 配置里已有 `client_max_body_size 64m`，如仍不足改大后 `systemctl reload nginx`。
- **证书申请失败？** 多为域名未解析到该 IP、80 端口未放行、或大陆服务器未备案。
- **apt / pip 很慢？** 香港地域访问境外源正常；大陆地域脚本已用腾讯云 PyPI 镜像，apt 可用腾讯云软件源。
- **想让手机随时访问？** 直接手机浏览器打开 `http://公网IP/`（或你的 https 域名）即可，已做触屏适配。
