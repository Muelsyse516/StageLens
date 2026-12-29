# StageLens（演练智镜）成员 2

肢体与手势指标、语音节奏统计及跨成员可复用的信号防抖。运行环境为 Windows 11、Python 3.14.6 和 MediaPipe Tasks 1.0.1。

## 运行

在项目根目录打开 PowerShell。实验和单元测试使用合成输入，摄像头演示所需文件见 [模型说明](assets/models/README.md)。

```powershell
python -m pip install -r requirements_member2.txt
python -m unittest discover -s tests -v
python tests/bench_experiment.py
python demo_member2.py --help
python demo_member2.py --camera 0
python demo_member2.py --camera 0 --audio --model-dir .\assets\models
```

摄像头窗口中，坐正并按 `B` 即可记录当前肩高。按 `Q`、`Esc` 或关闭窗口退出。`--audio` 使用默认麦克风。OpenCV 使用英文叠加文字，项目报告图表优先查找 Windows 中文字体。

## 模块

| 模块 | 入口与用途 |
| --- | --- |
| `core/vision/body_hand_engine.py` | `BodyHandEngine.detect` 处理 `uint8` BGR 图像，`draw_overlay` 返回绘制骨架的图像副本。 |
| `core/vision/gesture_posture.py` | `GesturePostureAnalyzer.update` 消费 `BodyHandFrame`，`analyze` 接受单独的 Pose 和 Hand 点序列。 |
| `core/vision/smoother.py` | `EMAFilter` 和 `OneEuroFilter` 平滑连续指标，`HysteresisStateMachine` 防抖，`MultimodalMetricSmoother` 按字段组合处理。 |
| `core/audio/rhythm.py` | `analyze_audio` 分析完整音频，`RhythmAnalyzer` 支持分块输入，`MicrophoneRhythmMonitor` 接入 sounddevice。 |

## 成员 1、3、4 联调契约

**时间与坐标**。建议每个视频会话在单一处理线程中使用一套检测引擎、分析器和滤波器。引擎时间用严格递增的非负整数毫秒，省略时用单调时钟。关键点分析和滤波时间用严格递增的秒。回放视频时可显式传入视频时间戳。点的 `x` 向右、`y` 向下，分别按图像宽高归一化。传入 `aspect_ratio=width / height` 做距离与角度的宽高比校正。

**成员 1 的可选输入**。`face_anchor=(nose_x, nose_y)` 可提供鼻尖。`FaceAnchor` 还可提供 `mouth`、`chin`、`left_temple`、`right_temple`、`crown` 及按图像宽度归一化的 `width`。可用的 Pose 0–10 点会补足几何参考。`baseline_shoulder_y` 使用同一机位下中性姿态的 `shoulder_y`，正式校准建议取多个有效帧的中位数。`posture_tilt_deg` 给出当前角度，可由调用方减去中性倾角后再判定告警。

**成员 3 的处理入口**。

```python
from dataclasses import asdict

from core.vision.body_hand_engine import BodyHandEngine
from core.vision.gesture_posture import GesturePostureAnalyzer

analyzer = GesturePostureAnalyzer()
with BodyHandEngine() as engine:
    # frame 为当前摄像头 BGR 图像
    detection = engine.detect(frame)
    metrics = analyzer.update(detection, aspect_ratio=frame.shape[1] / frame.shape[0])
    payload = asdict(metrics)
```

`BodyHandFrame.pose_landmarks` 是单人的点序列，`hand_landmarks` 是逐手的点序列，`handedness` 与手索引对齐。未检出时对应序列为空。`Landmark` 保留可选的 `z`、`visibility` 和 `presence`。可用 `dataclasses.asdict()` 将指标数据类转换成 JSON 兼容字段。传给 `MultimodalMetricSmoother` 的映射只含数字、布尔值或 `None`，分类字符串由调用方随最终布尔状态一起发布。

**成员 4 的视觉字段**。

| 字段 | 含义 |
| --- | --- |
| `posture_tilt_deg` | 画面右端肩点比左端低时为正，单位为度。肩点缺测时为 `null`。 |
| `shoulder_y` | 肩部中点的归一化纵坐标，供校准使用。肩点缺测时为 `null`。 |
| `body_sway_score` | 最近 1.5 秒的肩部中点水平位移标准差除以当前肩宽，范围 `[0, 1]`。肩点缺测时为 `null`。 |
| `shoulder_slouch_delta` | 当前肩高坐标减去基线，正值表示肩部下移。未提供基线或肩点缺测时为 `null`。 |
| `face_touch_detected`、`face_touch_type` | 接触状态和 `face_touch`、`chin_rest`、`hair_touch` 或 `null`。以手掌或指尖到面部区域的距离估算。有足够 Pose 深度时会排除悬在脸前的手。 |
| `hand_gesture_active`、`hand_gesture_energy` | 手掌相对躯干参考点的移动是否达到阈值，以及 `[0, 1]` 活跃度。与脸部发生接触的手不计入。 |

**共用防抖**。使用 `EMAFilter.update(value)` 或 `OneEuroFilter.update(value, timestamp_s)`。`HysteresisStateMachine` 在信号达到高阈值并持续足够时间时进入，在达到低阈值并持续足够时间时退出。状态翻转后进入冷却。组合器同名字段先滤波，再输出防抖布尔值。缺测或省略字段会清理滤波历史并中断状态机的持续计时。状态机保留当前状态，显式传入的 `None` 仍输出 `None`。换人、跳转或新会话时可调用 `reset()`。

**音频字段**。输入可为 `(样本数,)` 或 `(样本数, 声道数)` 的 NumPy 数组，浮点幅度推荐在 `[-1, 1]` 内，整数 PCM 自动归一化。默认采用 16 kHz、20 ms RMS 窗、`0.02` 发声阈值和 `1.25 s` 长停顿阈值。`RhythmAnalyzer.process` 接收任意长度分块，`snapshot` 读取已处理窗口，`finish` 计入末尾短窗。

| 字段 | 含义 |
| --- | --- |
| `duration_sec`、`rms`、`speaking` | 已统计的时长、最近一帧 RMS、最近一帧发声判定。 |
| `speech_ratio` | 达到 RMS 阈值的样本时长占比。 |
| `long_pause_count` | 首次发声之后，达到阈值的每段连续静音各计一次，包含末尾静音。 |
| `longest_pause_sec`、`current_pause_sec` | 首次发声以来的最长静音和当前连续静音时长，单位为秒。 |
| `volume_stability` | 发声帧 RMS 的 `1 / (1 + 变异系数)`，以时长加权。无发声时为 `0`。 |

## 对比实验

- 基线实验按 5 个坐姿高度和 5 个中性倾角组合得到 25 组仿真条件。每组先使用 30 帧中性姿态标定，再在同一批 160 帧上比较统一基线和个人基线。正常帧误报率的分母为该组正常帧数，总体准确率按全部评估帧计算。
- 防抖实验以 30 Hz 生成 30 秒信号，包含三个真实事件、低频漂移、随机噪声和尖峰。误报次数按真实非活动区间内开始的告警计数。进入或退出延迟从真实状态变更时刻算到本区间首次匹配的采样点。漏掉的响应在 JSON 中记为 `null`，延迟均值使用已响应的事件。
- 结果保存在 `outputs/experiments/`，包含 `summary.json`、`baseline_comparison.png`、`debounce_timeline.png` 和 `debounce_metrics.png`。结果对应固定随机种子的仿真输入。

## 服务端联调扩展

本分支整合早期分工中的 FastAPI、文档和评分模块，供现分工成员 3、4 评审。原有两个演示和语音分析器仍可单独运行。使用 Python 3.14，在项目根目录执行以下命令。仅运行服务时不需要启动两个独立演示。

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m pytest -q
.\.venv\Scripts\python.exe -m uvicorn backend.app:app --host 127.0.0.1 --port 8000
```

访问 http://127.0.0.1:8000/docs 调试 REST。服务只适合单机单进程。启动前如端口被占用可换 8001。默认关闭外部 AI。没有前端首页时根路径转至接口文档。

### 模型和文件

- 按[面部模型下载说明](README_member1.md#模型下载方式)和[姿态、手部模型说明](assets/models/README.md)把 face_landmarker.task、pose_landmarker_lite.task、hand_landmarker.task 放入 assets/models。可单独使用面部或体态引擎。均未安装时可从 [OpenCV 官方模型](https://github.com/opencv/opencv/blob/4.x/data/haarcascades/haarcascade_frontalface_default.xml) 下载原始 XML 放在同一目录，仅用于正脸框。均缺失时仍可录制与分析语音，视觉评分为空。请勿同时安装其他 OpenCV 发行包。
- PDF 直接解析，不含 OCR。PPTX 需可执行的 LibreOffice soffice 或 Windows PowerPoint。只处理可信文件。设置环境变量 TEST_OFFICE=1 可启用真实 PPTX 转换测试，TEST_CASCADE_DIR 可指向含上述 XML 的目录。
- data/ 存放页图、抓拍、无声 MP4、报告和明文 ai_settings.json。麦克风仅用于统计。启用 AI 后会向所配服务发送岗位及简历关键词、页文字片段或统计数据。不要提交本地数据。

### 服务接口与输入输出

1. POST /api/session/init 使用 multipart 表单。mode=interview 时传 interview_type（tech、hr 或 grad），可选 role、简历 PDF file 或每行一道的 questions。mode=presentation 时 file 必填，接受 PDF 或 PPTX。返回 session_id、segments 和 notice。每段含从零开始的 index、label、text、image_url 和 keywords。
2. 同源连接 /ws/session/{id}，依次发送下列消息。校准后等待 ready 再开始。GET /api/video/feed?overlay=true 读取 MJPEG。推送包括[接口草案](docs/interfaces.md)的会话、回答、毫秒时间、face、body、audio，以及 phase、segment_index、warnings。切题按时间区间生成新 segment_id，返回原题会累计该题耗时。
3. 汇报时 POST /api/session/{id}/qa 获取追加的追问段。POST /api/session/{id}/finish 返回 scores、segments、timeline、events、video_url，回放时使用事件 timestamp 秒数。GET /api/session/{id}/export?format=md 或 html 下载。会话索引仅在当前进程内有效。
4. GET 或 POST /api/settings/ai 读取或保存 enabled、base_url、model、api_key，读取仅返回 has_key 标志。POST /api/settings/ai/test 使用完整参数进行真实连接测试。增强调用失败时退回本地题库或规则。

```json
{"action":"start_calibrate"}
{"action":"start_session","target_duration":300}
{"action":"switch_segment","segment_index":1}
```

### Python 调用入口

| 函数 | 输入与返回 |
| --- | --- |
| backend.tracker.Tracker.process | BGR 帧和 calibrating 布尔值，返回 face、body、metrics、overlay。两套引擎共享递增时间戳，结束调用 close() |
| core.audio.session_rhythm.Rhythm.feed | 16 kHz PCM 和采样率，返回是否新增长停顿。finish() 结算并重建分析器，stats() 同时返回本次回答与该题累计值 |
| core.documents.parser.parse | 输入文件 Path、输出目录 Path、resume 标志，返回逐页文本列表，非简历模式写 PNG |
| core.scoring.advisor.advise | 配置、任务名和上下文字典，返回文本列表与可选降级提示 |
| core.scoring.evaluator.scores | 输入 Stats.row 生成的分段字典列表，输出注视、姿态、放松、发声、时间五项参考分，缺测项为 null。发声比例仅反映能量，不能衡量回答质量 |
