# StageLens 成员四独立版

请从本目录启动。这里保留前三周的文档解析、题库、练习评分、录像分析和报告导出。独立服务不导入主项目的人体、手势和语音节奏模块。

在仓库根目录打开 PowerShell，使用 Python 3.11 或更高版本。

```powershell
cd member4
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements_member4.txt
.\.venv\Scripts\python.exe -m uvicorn backend.member4_week1:app --host 127.0.0.1 --port 8004
```

打开 [复盘页](http://127.0.0.1:8004/week3)，点“载入样例”即可使用合成数据。另有[文档解析](http://127.0.0.1:8004/)和[采样评分](http://127.0.0.1:8004/week2)。在本目录运行 `python -m pytest -q tests` 时请使用同一虚拟环境。

## 可选组件

- 图片和扫描件 OCR 需在本目录用 `python -m venv .venv-ocr` 建立独立环境，再用 `.\.venv-ocr\Scripts\python.exe -m pip install -r requirements_ocr.txt` 安装依赖。PPTX 转换需要 LibreOffice。
- 真实视频需要本目录下的 `models/face_landmarker.task`、`models/pose_landmarker_lite.task` 和 `models/hand_landmarker.task`。模型未随代码提交。
- 中文转写使用 `models/paraformer/model_quant.onnx` 和 `models/paraformer/tokens.json`。声纹区分使用 `models/campplus.onnx`。请人工核对多人发言归属。
- 录像使用 V13 行为量表，依据有效观测和场景权重评分。有效维度不足三项或主体待核对时不显示录像总分。手工单项练习可以单独查看观测结果。行为分不表示教师给分。
- 旧版联调采样不再接收。请重新分析原始录像，或使用采样页的普通样例格式。
