# StageLens（演练智镜）

基于 Python 和 MediaPipe 的模拟面试项目，帮助练习者回看每道题的体态、手势和语音表现。

## 快速开始

Windows 推荐 Python 3.14（64 位）。下载仓库后解压，在根目录双击 **StageLens.bat**。首次运行会建立虚拟环境、安装依赖，并从 Google 下载缺少的三个视觉模型。网页会自动打开，请保留启动窗口。按 Ctrl+C 关闭服务。默认使用 http://127.0.0.1:8000/ ，端口占用时以窗口显示的地址为准。

1. **先看效果**　首页点「查看示例报告」，用合成数据体验时间轴和报告导出，无需摄像头。
2. **模拟面试**　选择面试类型，按需填写岗位、上传 PDF 简历或输入自定义问题。准备好后可先校准，再开始答题和切题。
3. **汇报答辩**　上传 PDF 或 PPTX，按页演练并追加追问。PPTX 需要本机转换工具，建议直接使用 PDF。
4. **复盘**　点「结束并查看复盘」，按题查看时长、行为评分与录像，导出 HTML 或 Markdown。首页保留最近五次练习的链接，请使用同一浏览器和端口。

同一时间只支持一场本机演练。模型下载失败可重试启动或按下方说明手动安装。设备或模型不可用时，缺测维度不纳入评分。行为分不代表回答正确性。实时练习保存无声录像，麦克风用于分析发声节奏。已有录像可从「录像复盘」导入，[扫描件 OCR、语音转写和说话人区分](member4/README.md)需另配组件。

默认使用本地规则。开启外部 AI 前请确认材料可以发给所配置的服务。录像、抓拍、报告和可能包含明文密钥的本地配置请勿上传。清理练习时可关闭服务后删除对应的 `data/<会话编号>/` 文件夹。

[组员提交指南](CONTRIBUTING.md) · [接口约定](docs/interfaces.md) · [面部与校准](README_member1.md) · [体态与语音](README_member2.md)

## 项目目录

| 目录 | 内容 |
| --- | --- |
| `core/vision`、`core/audio` | 视觉分析、滤波和语音节奏 |
| `tests` | 单元测试与仿真实验 |
| `backend`、`frontend` | FastAPI 服务、演练网页、实时视频流和校准提示组件 |
| `core/documents`、`core/scoring` | 文档解析、题库、评分与训练建议 |
| `member4` | 已接入演练台的复盘网页、录像分析、报告导出与测试 |

## 手动启动与测试

在仓库根目录打开 PowerShell。双击启动已完成安装时，可直接执行最后一行。

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe download_models.py
.\.venv\Scripts\python.exe run.py
```

运行 `.\.venv\Scripts\python.exe -m pytest -q` 检查主服务和复盘模块。可选的 `tests/browser_smoke.py` 需要额外安装 Playwright 和本机 Edge，使用模拟摄像头与麦克风。开发时可访问[接口文档](http://127.0.0.1:8000/docs)，详见[联调说明](README_member2.md#服务端联调扩展)。下面的独立演示请与主服务分开运行，以免占用相同设备。

### 面部校准与视线分析

按[面部模型说明](README_member1.md#模型下载方式)准备 `face_landmarker.task`，运行下方命令后按 C 平视镜头 3 秒。校准失败可按 C 重试，按 R 重置。

```powershell
.\.venv\Scripts\python.exe demo_member1.py --camera 0
```

### 体态、手势与语音

按[模型说明](assets/models/README.md)准备姿态和手部模型，再执行

```powershell
.\.venv\Scripts\python.exe demo_member2.py --camera 0 --audio
```

坐正后按 B 记录肩高，按 Q 退出。只测视频可去掉 `--audio`。

## 加入开发

团队共用 `main`。有写入权限的组员先同步，再提交自己负责的文件。首次加入或从旧分支迁移时，请看[组员提交指南](CONTRIBUTING.md)。
