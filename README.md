# StageLens（演练智镜）

基于 Python 和 MediaPipe 的模拟面试项目，帮助练习者回看每道题的体态、手势和语音表现。

**当前进度**　支持面部与体态独立演示、后端面试和汇报会话、文档解析、逐题评分与报告导出。成员 4 的复盘网页独立运行，尚未与主服务的实时面试会话连接。

## 体验复盘网页

按[成员 4 启动说明](member4/README.md)在 `member4` 目录创建独立环境并启动服务。打开[演练复盘](http://127.0.0.1:8004/week3)，点击 **载入样例** 即可查看合成数据，无需摄像头。也可查看[文档解析](http://127.0.0.1:8004/)和[采样评分](http://127.0.0.1:8004/week2)。

主服务使用端口 8000，复盘网页使用 8004。两个项目各有同名的 `backend` 和 `core` 包，请在各自目录中分别执行 `python -m pytest -q tests`。根目录默认只收集主项目测试。

[组员提交指南](CONTRIBUTING.md) · [接口约定](docs/interfaces.md) · [面部与校准](README_member1.md) · [体态与语音](README_member2.md)

## 项目目录

| 目录 | 内容 |
| --- | --- |
| `core/vision`、`core/audio` | 视觉分析、滤波和语音节奏 |
| `tests` | 单元测试与仿真实验 |
| `backend`、`frontend` | FastAPI 服务、视频流和前端校准提示组件 |
| `core/documents`、`core/scoring` | 文档解析、题库、评分与训练建议 |
| `member4` | 独立的复盘网页、录像分析、报告导出与测试 |

## 在 Windows 上运行

在仓库根目录打开 PowerShell。现有模块的开发环境为 Python 3.14.6。

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m pytest -q tests
.\.venv\Scripts\python.exe demo_member1.py --selftest
.\.venv\Scripts\python.exe tests/bench_experiment.py
Invoke-Item .\outputs\experiments
```

以上测试和图表使用合成数据，无需摄像头。实时演示请一次运行一个，按 Q 退出后再切换。

### 本地后端

```powershell
.\.venv\Scripts\python.exe -m uvicorn backend.app:app --host 127.0.0.1 --port 8000
```

访问 [接口文档](http://127.0.0.1:8000/docs)，在 `POST /api/session/init` 中选择 `interview` 并执行即可查看题目。实时演练需要连接 WebSocket，详见[联调说明](README_member2.md#服务端联调扩展)。按 Ctrl+C 停止服务。

默认使用本地题库。录像、报告及启用外部 AI 后保存的明文密钥位于已忽略的 `data/`，请勿上传或分享该目录。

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
