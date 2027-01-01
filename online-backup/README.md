# 线上备份 / 核对 / 恢复工具

用于「重新发布到 WorkBuddy 应用时不丢线上人员、权限和数据」。
只依赖 Python 标准库，文件：

| 文件 | 作用 |
| --- | --- |
| `online_client.py` | 线上实例最小 HTTP 客户端（先访问带 `sharecode` 的首页拿平台 Cookie，再由 CookieJar 自动携带 `sg_session`） |
| `online_backup.py` | 只读导出：管理员/用户与授权/每张数据表（含完整 Luckysheet 快照）/下载记录 → 本地 JSON |
| `online_restore.py` | `check` 只读比对线上与备份；`apply` 幂等补齐（重建缺失数据表与账号、对齐授权/角色/停用状态） |
| `selftest_local.py` | 本地自测：起两个临时服务，跑「备份 → 校验 → 模拟被清空 → 恢复 → 再校验」全流程 |

## 用法

```bash
# 1) 发布前备份（base_url 必须带 sharecode）
python online_backup.py "https://<你的应用域名>/?sharecode=<分享码>" <管理员账号> <密码> backup-YYYYMMDD-HHMMSS.json

# 2) 发布后核对（只读；有差异退出码 1）
python online_restore.py check "https://<你的应用域名>/?sharecode=<分享码>" <管理员账号> <密码> backup-YYYYMMDD-HHMMSS.json

# 3) 若线上被清空/有差异：按备份补齐（可重复执行）
python online_restore.py apply "https://<你的应用域名>/?sharecode=<分享码>" <管理员账号> <密码> backup-YYYYMMDD-HHMMSS.json --temp-password <临时密码>
```

## 说明与限制

- 备份文件含数据表全部内容与账号信息（**不含密码哈希**），请勿外传。
- 线上密码无法导出：`apply` 新建的账号统一使用 `--temp-password`（不传则随机生成并打印一次）；已存在账号的密码保持不变。
- 线上被清空（`needs_setup=true`）时，`apply` 会先用命令行给的管理员账号重新初始化，再按备份重建其余账号。
- 数据表重建后 ID 会变化，授权按「旧 ID → 新 ID」映射；授权值若已不在权限列中会被跳过并提示。
- 数据表按原 ID 升序重建，保持列表顺序一致；已存在同名表不覆盖（行数不同会提示）。
- 下载记录与操作日志属于历史流水，不在恢复范围内（备份文件里仅留作记录）。
- 工具会校验：数据表列表顺序、行数/列数/权限列/来源文件名/工作表名、权限列取值分布、前 60 行预览、每个账号的角色/显示名/停用/授权；快照哈希不同仅作提示。
