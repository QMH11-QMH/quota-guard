# 额度守护 · Codex / ChatGPT Quota Guard

Windows 桌面工具：实时监测 ChatGPT / Codex 共享额度，预测消耗速率与触线时间，在额度触线时**真暂停**长任务、额度恢复后**真续跑**，并可把本机已有的 Codex 聊天一键托管给守护器。锁屏时仍可持续监测、预警与托管执行。

> 本项目为本地个人工具，仅读取本机已有的 Codex 登录态与会话数据，不上传任何凭据，也不修改官方接口返回结果。

---

## 核心功能

| 功能 | 说明 |
| --- | --- |
| **实时额度读数** | 独立读数进程直接访问官方用量接口，显示 5 小时窗口与每周窗口剩余百分比、重置倒计时；与 ChatGPT 桌面端「用量」数据一致。同时支持预览模式与桌面端 UIA 读取兜底 |
| **消耗预测** | 基于近 60 分钟趋势与 30 天历史采样（`history.jsonl`），估算当前消耗速率、预计触线时间，并绘制趋势曲线与分时段柱状图 |
| **提前预警 / 阈值暂停** | 可分别设置「提前预警」和「暂停阈值」；触线后发出托盘通知与提示音，避免额度见底 |
| **托管任务 · 真暂停 / 真续跑** | 守护器通过 `codex exec --json` / `codex exec resume --json` 分步执行任务。额度触线时**直接终止 CLI 进程树**，不再发出任何请求（零额度损耗）；额度恢复后用同一 `thread_id` 从会话断点续跑，不重复已完成工作。全程不依赖桌面 UI，锁屏 / 切窗口均有效 |
| **一键托管已有聊天** | 从 `~/.codex` 读取本机聊天列表，选中后交给守护器接管；桌面端与 CLI 共用同一 `thread_id` |
| **历史与统计** | 30 天额度历史、事件记录、暂停/恢复次数统计，支持导出 CSV |
| **可滚动日志页** | 守护器事件、读数状态、托管任务执行事件独立成页，支持上滚回看、暂停跟随、清空与导出 |
| **外观与渐变玻璃** | 17 套主题（深海蓝、Nord、Catppuccin、Tokyo Night、Dracula、Gruvbox、F1 系列等）与 68 张内置壁纸；整窗合成一张羽化渐变底图，卡片与文字无硬边，可实时调节卡片浓度 |
| **托盘常驻** | 可隐藏到系统托盘，双击托盘图标恢复窗口 |

---

## 快速开始

### 环境要求

- Windows 10 / 11
- Python **3.11+**（安装时勾选 `Add python.exe to PATH`）
- 本机已登录 Codex CLI 或 ChatGPT 桌面端（即存在 `~/.codex/auth.json`）
- 托管任务功能需要本机可运行 `codex.exe`（Codex CLI / 桌面端自带）

### 安装依赖

```bat
py -3 -m pip install customtkinter Pillow numpy pywinauto
```

| 依赖 | 用途 |
| --- | --- |
| `customtkinter` | 界面控件 |
| `Pillow` | 壁纸裁剪、磨砂与羽化渐变合成 |
| `numpy` | 趋势与统计计算 |
| `pywinauto` | 桌面端用量弹窗 UIA 读取与桌面端任务暂停兜底 |

### 启动

直接双击根目录下的 **`start_guard.bat`**（会自动定位 `pythonw.exe`，无控制台窗口），或手动运行：

```bat
py -3 quota_guard_ui.py
```

首次启动后，在「监测」页即可看到 5 小时 / 每周剩余额度与趋势图；「任务」页可以新建托管任务或从本机聊天列表中一键托管。

---

## 界面说明

守护器共 5 个标签页：

1. **监测**：剩余额度卡片、消耗速率与触线预测、近 60 分钟趋势图、预警/暂停阈值滑块、隐藏到托盘等快捷操作
2. **历史与统计**：30 天额度走势、分时段柱状图、暂停/恢复统计与 CSV 导出
3. **任务**：托管任务队列、状态与操作（开始 / 暂停 / 恢复 / 删除）、从本机聊天列表一键托管；手写表单默认折叠，点右上角「展开手写表单」可自定义步骤
4. **外观**：主题切换、壁纸切换、卡片浓度与玻璃透明度调节
5. **日志**：事件与执行日志，支持滚动回看、清空与导出

> **关于锁屏**：额度读数、预测、预警、通知以及「托管任务」的暂停/续跑均不依赖桌面窗口，锁屏时照常工作；通过桌面端 UIA 直接暂停/续跑桌面端聊天的方式需要 ChatGPT 窗口可见。

---

## 命令行模式

除图形界面外，也提供无界面的命令行守护器与读数进程：

```bat
py -3 quota_guard.py                       :: 默认阈值 2%，每 10 秒轮询
py -3 quota_guard.py --threshold 5 --interval 15
py -3 quota_guard.py --dry-run             :: 只监测记录，不执行暂停/继续
py -3 quota_guard.py --status              :: 打印当前状态并退出
py -3 quota_guard.py --stop                :: 停止后台守护进程
py -3 quota_reader.py                      :: 单次读取官方用量接口并写入快照
```

`quota_reader.py` 优先直连官方接口以避开 IDE 注入的失效代理，直连失败再回退系统代理；内部用 Windows 互斥体保证单实例，父界面退出后自动结束，不会残留孤儿进程。

---

## 工作原理

```
~/.codex/auth.json ──► quota_reader.py ──► snapshot.json / history.jsonl
                                                │
                              ┌─────────────────┼──────────────────┐
                              ▼                 ▼                  ▼
                       quota_guard_ui.py   quota_stats.py    quota_executor.py
                       （渐变玻璃 GUI）     （预测与统计）     （codex exec 分步执行）
                                                                   │
                                                      额度触线 → 终止进程树
                                                      额度恢复 → exec resume 续跑
```

- **真暂停**：额度低于阈值时终止 CLI 进程树，不发送任何新请求，因此不会消耗额度；当前步骤号、会话 `thread_id`、事件记录作为结构化断点落盘
- **真续跑**：恢复后使用同一 `thread_id` 调用 `codex exec resume --json`，并附带续跑提示，核对已完成文件后从断点继续
- **会话来源**：`quota_sessions.py` 解析 `~/.codex/session_index.jsonl` 与 `sessions/`，桌面端与 CLI 共享会话 ID
- **路径覆盖**：若 Codex CLI 升级导致内置路径失效，可在 `.workbuddy/quota_guard/codex_path.txt` 写入新的 `codex.exe` 完整路径，或设置环境变量 `QUOTA_CODEX_EXE`

---

## 数据与配置文件

所有运行数据保存在项目目录下的 `.workbuddy/quota_guard/`（已加入 `.gitignore`，不会提交到仓库）：

| 文件 | 内容 |
| --- | --- |
| `snapshot.json` | 最新一次额度读数快照与状态 |
| `history.jsonl` | 额度历史采样（约 55 秒一次，保留 30 天） |
| `events.jsonl` | 预警、暂停/恢复等界面事件 |
| `tasks.json` / `task_events.jsonl` | 托管任务定义与执行事件 |
| `task_checkpoint.md` / `checkpoint.md` | 断点记录 |
| `state.json` / `guard.pid` | 命令行守护器状态与进程号 |
| `theme.json` | 当前主题、壁纸与卡片浓度设置 |
| `codex_path.txt` | 可选的自定义 `codex.exe` 路径 |

主题与壁纸配置位于 `quota_themes.py`、`wallpapers/mapping.json`。

---

## 目录结构

```
.
├── quota_guard_ui.py      # 主界面：渐变玻璃渲染、五个标签页、托盘、主题联动
├── quota_reader.py        # 独立额度读数进程（官方用量接口）
├── quota_guard.py         # 命令行守护器：UIA 监测与暂停/续跑兜底
├── quota_executor.py      # 托管执行器：codex exec 分步执行、真暂停/真续跑
├── quota_sessions.py      # 本机 Codex 会话列表读取
├── quota_stats.py         # 历史统计、消耗速率与触线预测
├── quota_themes.py        # 17 套主题与配色定义
├── quota_glass.py         # 玻璃文字、仪表、可滚动日志控件
├── quota_wallpapers.py    # 壁纸素材生成与映射工具
├── wallpapers/            # 68 张内置壁纸与 assets
├── quota_guard.ico        # 窗口与托盘图标
└── start_guard.bat        # Windows 双击启动脚本
```

---

## 常见问题

**Q：提示「本地 Codex 登录态缺少 access_token / account_id」？**
先在终端运行 `codex login` 或登录 ChatGPT 桌面端，确保 `~/.codex/auth.json` 存在且包含有效登录信息。

**Q：界面显示「读数快照已过期」或 502？**
读数进程优先直连官方接口，失败时回退系统代理。若本机使用了代理软件，检查代理是否可用；也可单独运行 `py -3 quota_reader.py` 排查错误输出。

**Q：找不到 `codex.exe`？**
Codex 升级后 WindowsApps 下的版本目录会变化。按上文在 `.workbuddy/quota_guard/codex_path.txt` 写入实际路径，或设置 `QUOTA_CODEX_EXE` 环境变量。

**Q：托管任务会不会和桌面端冲突？**
会。托管后请勿在 Codex 桌面端同时运行同一聊天，以免两边写入同一会话造成冲突。

**Q：为什么有两个暂停机制？**
「托管任务」通过 CLI 进程树终止实现锁屏有效的真暂停；桌面端 UIA 方式作为历史兼容路径，需要 ChatGPT 窗口可见。推荐优先使用「任务」页的托管方式。

---

## 安全与隐私说明

- 代码中**没有**硬编码任何 token、密钥或密码；仅在运行时读取本机 `~/.codex/auth.json` 中的登录态
- 所有额度数据、日志与断点均保存在本地 `.workbuddy/quota_guard/`，不向第三方服务发送
- `wallpapers/` 中的素材请自行确认来源与授权；如需私有分发，可将仓库设为 Private 或替换素材

---

## 许可证

未附加开源许可证，仅供个人学习与本地使用；如需二次分发请先联系作者。
