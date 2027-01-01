# 表格授权下载（SheetGate）

上传 Excel 表格 → 选一列作为权限列（主键）→ 给账号授权该列中的值 → 成员登录后只看到 / 只下载自己有权限的行；管理员可在线编辑整本工作簿（Luckysheet，与 WPS 在线表格同级的编辑能力）、管理账号与授权、查看操作日志。

## 目录

| 路径 | 说明 |
| --- | --- |
| `sheetgate/` | 主应用：Python 3 标准库 WSGI 服务 + SQLite（WAL），唯一第三方依赖 `openpyxl`；前端为原生 HTML/CSS/JS + 本地打包的 Luckysheet / LuckyExcel。详见 [`sheetgate/README.md`](sheetgate/README.md) |
| `sheetgate/deploy/` | 部署到自有服务器（腾讯云轻量应用服务器）的教程、systemd 服务、Nginx 配置、一键部署与 HTTPS 脚本 |
| `online-backup/` | WorkBuddy 在线发布的备份 / 核对 / 恢复工具（纯标准库）：发布前导出线上账号、授权、每张数据表完整快照，发布后逐项比对，必要时用备份重建。详见 [`online-backup/README.md`](online-backup/README.md) |

## 快速开始

```bash
cd sheetgate
pip install -r requirements.txt
python app.py            # 默认 http://127.0.0.1:8000 ，首次打开会引导创建管理员
# 或 Windows 双击 start.bat
```

环境变量：`PORT`（默认 8000）、`HOST`（默认 0.0.0.0）、`DATA_DIR`（默认 `./data`，存放 `app.db`）、`TRUSTED_PROXIES`（可信反向代理 IP/CIDR，用于操作日志记录真实客户端 IP）。

运行测试：

```bash
cd sheetgate
python -m unittest tests.test_app -v    # 36 项端到端测试
```

在线备份工具自测：

```bash
cd online-backup
python selftest_local.py                # 起临时服务跑「备份 → 校验 → 模拟清空 → 恢复 → 再校验」
```

## 说明

- 数据默认存放在 `sheetgate/data/app.db`（SQLite）。**仓库不包含任何真实业务数据、账号库或线上备份**：`sheetgate/data/`、`online-backup/backup-*.json` 已由 `.gitignore` 排除。
- `sheetgate/static/vendor/` 中的 Luckysheet（MIT）与 LuckyExcel（MIT）为本地静态资源，不依赖外网 CDN，部署到内网也可用。
- 线上数据与本地数据互不相通，各自独立。
