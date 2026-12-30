# StageLens 复盘模块

请按[根目录说明](../README.md)启动完整应用。文档解析、采样评分和复盘页面分别位于 `/documents`、`/week2`、`/week3`。若只调试复盘模块，在仓库根目录用已安装项目依赖的环境执行 `python -m uvicorn member4.backend.member4_week1:app --host 127.0.0.1 --port 8004`。单独启动时无法使用实时演练。模块测试命令为 `python -m pytest -q member4/tests`。

## 可选组件

- 图片和扫描件 OCR 需在本目录用 `python -m venv .venv-ocr` 建立独立环境，再用 `.\.venv-ocr\Scripts\python.exe -m pip install -r requirements_ocr.txt` 安装依赖。PPTX 转换需要 LibreOffice。
- 优先使用仓库根目录的 assets/models，亦可使用本目录下的 `models/face_landmarker.task`、`models/pose_landmarker_lite.task` 和 `models/hand_landmarker.task`。模型未随代码提交。
- 中文转写使用 `models/paraformer/model_quant.onnx` 和 `models/paraformer/tokens.json`。声纹区分使用 `models/campplus.onnx`。请人工核对多人发言归属。
- 录像使用 V13 行为量表，依据有效观测和场景权重评分。有效维度不足三项或主体待核对时不显示录像总分。手工单项练习可以单独查看观测结果。行为分不表示教师给分。
- 旧版联调采样不再接收。请重新分析原始录像，或使用采样页的普通样例格式。
