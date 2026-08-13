# DeepSeek Companion MultiProvider 0.5.0

Windows 桌面 AI 陪伴程序，包含多模型 API、汐汐桌宠、本机语音、安全画面观察、图片与文件读取、主动陪伴和排程功能。

## 下载

一般使用者请前往右侧 **Releases**，下载：

- `DeepSeekCompanionMultiProvider-Setup-0.5.0.exe`：Windows 安装版（推荐）
- `DeepSeekCompanionMultiProvider-Portable-0.5.0.zip`：免安装便携版

安装包不包含作者的聊天记录、记忆、API Key、设定、日志、OCR 内容、截图或其他 AppData 用户资料。首次启动会在每位使用者自己的 Windows 帐户中建立独立资料。

## 0.5.0 重点

- DeepSeek、OpenAI GPT、Gemini、Claude、OpenRouter 与相容 API 切换。
- 支援贴上、拖入或选择图片；非视觉模型自动使用 Windows 本机 OCR。
- 文件读取、Markdown 回复另存、安全画面观察与敏感内容过滤。
- 汐汐桌宠行走、睡眠、表情与居家互动动画。
- VoxCPM2 本机克隆语音，Windows SAPI 备用。
- 外出状态会持续保留，只有使用者明确说回家才解除；电脑活动不会被误认为回家证据。
- 外出期间可显示无声的在家动态或内心独白。
- 可识别常见前台游戏并进行不剧透的轻量游戏话题；不会读取账号、按键、存档或具体战况。

## 隐私与资料位置

- API Key 储存在 Windows Credential Manager，或使用者范围的 DPAPI 加密档案。
- 聊天与记忆仅存在该使用者电脑的 `%APPDATA%\DeepSeekCompanionMultiProvider\`。
- 截图与图片原图只用于当次请求，不写入聊天数据库。
- 安全观察的截图只在本机记忆体进行 OCR，不保存原图。
- 卸载或升级不会主动删除使用者的聊天、设定与记忆。

## 使用需求

- Windows 10 或 Windows 11（64 位）
- 至少一个所选 AI 平台的 API Key
- VoxCPM2 语音功能需自行准备相容的本机运行环境；不使用时可切换 Windows SAPI

## 安全说明

这是尚未购买代码签章凭证的个人发行版本，Windows SmartScreen 可能显示未知发布者。请只从本仓库的 Releases 下载，并核对 Release 页面提供的 SHA-256。

## 开发

源码快照不包含真实用户资料、运行数据库、设定、日志、截图、测试运行产物或开发历史。使用 Python 3.10+：

```powershell
py -3.11 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
.\.venv\Scripts\python.exe -m app.main
```

角色与语音素材保留原作者权利；未经许可请勿将素材用于其他项目或商业用途。
