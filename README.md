# StageLens（演练智镜）

基于 Python 和 MediaPipe 的模拟面试项目，帮助练习者回看每道题的体态、手势和语音表现。

**当前进度**　`main` 提供面部校准与体态手势两套独立演示，支持视线分析、语音节奏和防抖。网页面试和逐题复盘尚未接入。

[组员提交指南](CONTRIBUTING.md) · [接口约定](docs/interfaces.md) · [面部与校准](README_member1.md) · [体态与语音](README_member2.md)

## 项目目录

| 目录 | 内容 |
| --- | --- |
| `core/vision`、`core/audio` | 视觉分析、滤波和语音节奏 |
| `tests` | 单元测试与仿真实验 |
| `backend`、`frontend` | 预留给服务和网页 |
| `core/documents`、`core/scoring` | 预留给文档解析与评分 |

## 在 Windows 上运行

在仓库根目录打开 PowerShell。现有模块的开发环境为 Python 3.14.6。

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
.\.venv\Scripts\python.exe demo_member1.py --selftest
.\.venv\Scripts\python.exe tests/bench_experiment.py
Invoke-Item .\outputs\experiments
```

以上测试和图表使用合成数据，无需摄像头。实时演示请一次运行一个，按 Q 退出后再切换。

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
