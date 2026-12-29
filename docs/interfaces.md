# 面试联调接口

通过 `POST /api/session/init` 创建会话，再连接 `/ws/session/{session_id}`。完整请求示例见[服务端说明](../README_member2.md#服务端联调扩展)。

发送 `{"action":"start_calibrate"}` 后，读取消息中的 `calibration`。通常采样 3 秒，样本不足时最多采样 6 秒。设备启动和采样合计等待上限为 10 秒。只有 `status=completed` 代表基线生效。若为 `failed`，请显示 message，允许重试或跳过。等 `phase=ready` 后再发送 `{"action":"start_session"}`。

1. 成员 3 统一采集摄像头和音频。每次面试创建独立的分析器，视频帧采用 uint8 BGR。传给 detect 的时间为严格递增的会话毫秒数。滤波器使用秒。
2. 成员 1 在同一帧提供可选鼻尖坐标 face_anchor=(x,y)，原点为左上角，分别按宽高归一化。校准时取有效肩高中位数传给 baseline_shoulder_y。
3. 成员 2 通过 [Python 调用示例](../README_member2.md)返回视觉指标。音频由 RhythmAnalyzer.process 分块接收，默认单声道 16 kHz。发声率是能量阈值统计，不能单独判定回答质量。
4. 每次回答分配唯一 segment_id。切题后本次回答的 speech_ratio 和 long_pause_count 从头统计。回到同一题时，voice_ratio 和 long_pauses 包含这道题之前的回答。最终报告按题累计。
5. 成员 4 按题聚合，缺测的数值用 null 表示，不计入平均值。连续多帧的同一次摸脸按状态进入次数统计。

以下是推送消息的示意片段，省略其他字段。时间相对于会话开始，角度单位为度。

```json
{
  "session_id": "demo",
  "segment_id": "s1",
  "segment_index": 0,
  "phase": "running",
  "timestamp_ms": 2200,
  "face": null,
  "body": {"posture_tilt_deg": 4.2, "face_touch_detected": false},
  "audio": {"speech_ratio": 0.6, "long_pause_count": 0}
}
```

联调时连续回答两题，在第一题发声后停顿两秒，第二题连续说话。确认第一题记录长停顿，第二题计数从零开始。再遮挡肩部，检查角度显示为缺测。
