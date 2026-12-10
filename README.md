# Gemini + Codex 本地连接助手

如果你订阅了 Google AI Pro，Antigravity（反重力）的额度不够用，又习惯在 Gemini 里谈需求，可以让 Gemini 桌面端指挥你自己的 Codex 干活。

选好一条 Codex 聊天，在 Gemini 里说「让 Codex 看看这次改动有没有漏掉边界情况」。Gemini 会把任务发到那条聊天，等 Codex 审完，再把结果带回来。写代码也可以这样交给 Codex；想自己接手时，直接回到原聊天继续。

助手通过本地 MCP 连接两个桌面 App。Codex 使用你已登录的账号，工作区、模型、推理档位和文件权限都沿用原聊天的设置。

[下载安装包](https://github.com/ivan1223-ww/gemini-codex-bridge/releases/latest) · [查看构建和安装测试](https://github.com/ivan1223-ww/gemini-codex-bridge/actions/workflows/release.yml)

![助手预览，左侧按工作区选择 Codex 聊天，右侧复制绑定指令](docs/desktop.png)

## 安装

| 系统 | 下载与安装 |
| --- | --- |
| macOS，Apple 芯片 | 下载 `GeminiCodex-macOS-arm64.dmg`，打开后把助手拖入 Applications。 |
| Windows，Intel 或 AMD 64 位 | 下载 `GeminiCodex-Windows-x64-Setup.exe`，按提示安装，然后从开始菜单打开。安装在当前用户目录。 |

安装包随附 Python 与 Qt。请另外安装 Gemini 桌面端和支持 `codex queue` 的 Codex，并登录自己的账号。macOS 安装包未经 Apple 公证，Windows 安装程序未经 Authenticode 签名。下载页提供 SHA-256 校验值。

每次发布都会在 Windows x64 和 Apple 芯片 Mac 的原生环境安装助手，并从打包的连接器用官方 Codex CLI、临时工作区和本地模拟模型验证绑定、换绑和任务收发。v0.6.1 还在 Mac 上登录 Gemini 桌面端实测了绑定与任务转接。Windows 上的 Gemini 桌面授权流程尚未实测。[安装测试记录](https://github.com/ivan1223-ww/gemini-codex-bridge/actions/workflows/release.yml)

## 第一次连接

1. 在 Codex 桌面端选择工作区和模型，创建聊天并发出第一条消息。普通文件夹也可以作为工作区。
2. 打开助手，点右上角的 **配置 Gemini**，复制 MCP 命令。在 Gemini 桌面端的 **自定义 → 关联应用 → ＋自定义 → 本地 MCP** 粘贴，然后在权限页确认关联。该操作每台电脑做一次。
3. 在 Gemini 任务中用 **@** 选中刚添加的连接，发送「请检查本地连接」。助手顶部出现 **已收到 MCP 调用**，表示这个连接实际用过一次。
4. 在助手左侧按工作区找到 Codex 原聊天，点 **复制绑定指令**，粘贴到目标 Gemini 任务。助手显示 **等待首条任务** 后，在复制指令后的十分钟内发送首条任务。助手接受任务后，绑定正式生效。

## 使用中

- Gemini 会复核 Codex 的问题和方案，遇到会影响结论的疑点可以集中追问一轮。Codex 收到的任务会附上协作要求，邀请它质疑前提、说明依据、提出替代方案。已有 Gemini 绑定可以用 **连接设置 → 复制协作指令** 更新对话中的约定。
- 助手和接收任务的 Codex 聊天应保持打开。任务长时间排队时，到 Codex 原聊天查看队列，必要时从队列启动消息。
- **暂停转接**可以随时把操作交回自己。已经送进 Codex 队列的消息可以在那里停止或移除。助手只回传与这次任务匹配的答复；同一轮混入手动消息时，请到原聊天阅读结果。
- 要使用 `xhigh` 或 `ultra`，在 Codex 原聊天里选择。助手显示最近读到的设置。换绑时，旧绑定可以用到新对话的首条任务被助手接受为止。
- Windows 使用本机的 Codex 和工作区。助手优先查找 PATH 中的 `codex.exe`，也支持官方 npm 安装和 Node。找不到时，在 **连接设置 → Codex 程序位置** 选择原生 `codex.exe`。两个桌面应用须使用同一用户环境。Gemini 是否提供本地 MCP 入口取决于你安装的桌面版本。
- MCP 通过本地 STDIO 和当前用户的临时目录通信，无需端口、隧道或公网域名。Gemini、Codex 各自按自己的账号处理模型请求。请把绑定口令只发给你要使用的 Gemini 任务。

## 从源码运行或打包

在 macOS 或 Windows 安装 Python 3.12，打开项目目录运行以下命令。

```sh
python -m venv .venv
```

macOS 用 `source .venv/bin/activate`，Windows PowerShell 用 `.\.venv\Scripts\Activate.ps1`。随后运行以下命令。

```sh
python -m pip install -r desktop-requirements.txt
python desktop.py
```

`python build_desktop.py` 生成当前平台的应用。macOS 运行 `bash packaging/macos.sh` 生成 DMG，Windows 使用 Inno Setup 6 编译 `packaging/windows.iss` 生成安装程序。GitHub Actions 在两个原生系统上构建，从安装介质启动助手，并通过发布包内的连接器完成 MCP 往返检查。Gemini 登录后的界面授权和真实模型回复需在用户环境中验证。

## 许可证

项目源码使用 [MIT](LICENSE)。安装包中 Python、Qt 等组件的来源与许可证见[第三方说明](licenses/NOTICE.md)。本项目由社区独立开发。
