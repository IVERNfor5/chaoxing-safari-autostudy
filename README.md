# 学习通（超星）Safari 自动学习脚本（macOS）

通过 **Orca 的 Computer Use CLI** 在后台驱动 **已登录学习通的 Safari 窗口**，自动完成学习通课程的视频和文档任务点：按章节顺序播放视频、翻阅文档、核对目录总进度，并通过 macOS 通知每 10 分钟汇报一次「已完成 X/339」。

不依赖账号密码，也不抓取或保存任何登录 cookie —— 直接操作你本机已登录的 Safari 窗口。

> ⚠️ 本工具仅供个人学习与技术研究使用。请遵守所在学校和学习通平台的使用规定，使用风险自负。

## 功能

- **按目录顺序自动推进**：从指定小节开始，自动点 `Next` 进入下一节
- **视频**：真实播放并等待服务端「任务点已完成」，卡住时自动重新点击播放
- **文档**：自动分页滚动后等待阅读计时
- **总进度核实**：每完成一节回目录读取「Tasks Completed: X/Y」
- **每 10 分钟 macOS 通知**汇报总进度
- **异常自愈**：
  - Safari 内容进程白屏 → 自动点击 Reload
  - 刚加载完页面点 `Next` 被吞 → 短等验证后自动重试
  - 章节还有未完成任务点时弹出的提示框 → 自动点击提示里的 `Next` 继续
  - 学习通账号提示弹窗 → 自动关闭并返回课程页
- **跳过不能自动完成的任务**：`必交作业`、`Chapter Quiz` / 思考题类任务点会跳过（不会被计入完成）

## 环境要求

- macOS（使用了 AppleScript 通知、`caffeinate`、`launchctl`）
- Safari，已登录学习通并打开课程
- [Orca](https://orca.so)（脚本通过 `/Applications/Orca.app/Contents/Resources/bin/orca computer` 在后台操作 Safari 的无障碍树）
  - 也可用环境变量 `ORCA_CLI_COMMAND` 指定 orca 路径
- Python 3（仅用标准库，无需 pip 安装依赖）
- 首次使用需在 系统设置 → 隐私与安全性 → 辅助功能 中允许 Orca 控制 Safari

## 使用

### 1. 找到 Safari 窗口 ID

```bash
orca computer list-windows --app Safari --json
```

记下学习通窗口的 `id`。脚本也可以不传 `--window-id`，默认取 Safari 的第一个窗口。

### 2. 查看课程目录，确定起始小节

先在 Safari 打开课程目录页（显示 `Tasks Completed: X/Y` 的页面），目录里的小节名称即 `key`，例如：

```
6.3.2.1 糖酵解途径
6.3.8 血糖与血糖调节
```

从该小节开始会自动向后遍历。如果该小节已完成，脚本会自动从最近一个已记录 URL 的小节恢复。

### 3. 运行

前台试跑（只处理 1 个小节，方便观察）：

```bash
python3 shuake.py --limit 1
```

后台常驻（主脚本）：

```bash
python3 shuake_bg.py --window-id 123456 --start-key "6.3.2.1 糖酵解途径"
```

常用参数：

| 参数 | 说明 |
|---|---|
| `--window-id ID` | Safari 窗口 ID（不传则取第一个 Safari 窗口） |
| `--start-key KEY` | 起始小节名称，默认 `6.3.2.1 糖酵解途径`（按自己的课程修改） |
| `--start-url URL` | 起始小节的 studentstudy 链接（默认从上次保存的状态文件里读取） |
| `--no-transit` | 不按 `Next` 顺序遍历，只重试目录里未完成的小节 |
| `--first-report TS` | 首次进度通知的 Unix 时间戳（之后每 600 秒一次） |

### 4. 用 launchd 托管（崩溃自动重启，合盖/锁屏也能继续）

```bash
launchctl submit -l local.chaoxing.biochem \
  -o /tmp/chaoxing.out -e /tmp/chaoxing.err -- \
  /usr/bin/python3 -u "/path/to/shuake_bg.py" \
  --window-id 123456 --start-key "6.3.2.1 糖酵解途径"

# 查看状态 / 停止
launchctl print gui/$(id -u)/local.chaoxing.biochem
launchctl remove local.chaoxing.biochem
```

> 后台任务运行在本机：关机后会停止；合盖进入睡眠会暂停播放和通知。只锁屏/熄屏可继续运行，前提是保持联网且 Safari 窗口保持打开。

### 5. 停止

```bash
touch shuake.stop        # 前台脚本
touch shuake_bg.stop     # 后台脚本
```

## 文件说明

| 文件 | 说明 |
|---|---|
| `shuake.py` | 核心库（无障碍树解析、点击、视频等待、文档滚动）+ 前台按目录顺序处理脚本 |
| `shuake_bg.py` | 后台守护脚本：按 `Next` 顺序遍历、失败重试、总进度核对、定时通知、状态续传 |
| `shuake_state.json` / `shuake_bg_state.json` | 运行时生成的状态（已 gitignore，含课程 URL，勿提交） |
| `*.log` | 运行日志（已 gitignore） |

## 工作原理

1. 通过 `orca computer get-app-state` 获取 Safari 窗口的无障碍树文本
2. 解析出 `Tasks Completed`、小节列表、`button Next`、`播放视频` 等元素索引
3. 通过 `orca computer click --element-index N` 进行后台点击（不抢前台键盘/鼠标）
4. 视频按页面进度等待任务点完成；文档滚动后等待阅读判定
5. 状态写入 `shuake_bg_state.json`，重启后可续传

## 已知限制

- 仅支持 macOS + Safari + Orca 环境
- `必交作业` 与思考题/章节测验类任务点不会被自动完成（脚本会跳过）
- 页面文案依赖学习通当前的中英文界面（`Tasks Completed`、`Next` 等），平台改版后可能需要调整解析规则

## License

[MIT](LICENSE)
