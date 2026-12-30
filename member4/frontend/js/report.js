function add(parent, tag, text, className) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  node.textContent = text;
  parent.append(node);
  return node;
}

// 导出端使用 Python 的就近舍入。精确落在两个十分位中间时取偶数。
const points = (value) => {
  if (value == null) return "—";
  if (value % 1 === .25) return `${Math.floor(value)}.2`;
  return value.toFixed(1);
};
function name(segment) {
  if (!segment) return "未知分段";
  return `第 ${segment.index} ${segment.time_window ? "段" : segment.kind === "slide" ? "页" : "题"}`
    + (segment.title ? ` · ${segment.title}` : "");
}

function segmentLabel({ segment }) {
  const unit = segment.time_window ? "段" : segment.kind === "slide" ? "页" : "题";
  const tenths = Math.round(segment.start_s * 10);
  const minutes = Math.floor(tenths / 600);
  const seconds = (tenths % 600 / 10).toFixed(1).padStart(4, "0");
  return `第 ${segment.index} ${unit} (${minutes}:${seconds})`;
}

export function createReportView(root = document) {
  const get = (id) => root.querySelector(`#${id}`);
  const video = get("recording");
  const playbackStatus = get("playback-status");
  let radar;
  let segmentChart;
  let objectURL;
  let pendingSeek;

  function setRecording(source, label) {
    if (objectURL && objectURL !== source) {
      URL.revokeObjectURL(objectURL);
      objectURL = undefined;
    }
    pendingSeek = undefined;
    if (source) video.setAttribute("src", source);
    else video.removeAttribute("src");
    video.load();
    get("recording-label").textContent = label;
    playbackStatus.textContent = "";
  }

  function showReference(segment, event) {
    const previews = [
      ["slide-reference", "slide-reference-image", segment?.page_image_url],
      ["snapshot-reference", "snapshot-reference-image", event?.snapshot_jpeg
        ? "data:image/jpeg;base64," + event.snapshot_jpeg : event?.snapshot_url],
    ];
    for (const [card, image, url] of previews) {
      const target = get(image);
      get(card).hidden = !url;
      if (url) {
        target.hidden = false;
        target.src = url;
      } else {
        target.removeAttribute("src");
      }
    }
    get("visual-references").hidden = !previews.some(([, , url]) => url);
    get("reference-status").textContent = "";
  }

  for (const id of ["slide-reference-image", "snapshot-reference-image"]) {
    get(id).addEventListener("error", () => {
      const image = get(id);
      if (!image.hasAttribute("src")) return;
      image.hidden = true;
      get("reference-status").textContent = "关联图片已过期或无法读取。";
    });
  }

  function seek(time) {
    if (!video.hasAttribute("src")) {
      playbackStatus.textContent = "请先选择对应的录像。";
      return;
    }
    if (video.error) {
      playbackStatus.textContent = "当前录像无法播放，请选择浏览器支持的 MP4 或 WebM。";
      return;
    }
    if (video.readyState < 1) {
      pendingSeek = time;
      playbackStatus.textContent = "正在加载录像…";
      return;
    }
    if (time >= video.duration && time > 0) {
      playbackStatus.textContent = "该时间点超出可播放范围，请确认录像和采样使用同一时间起点。";
      return;
    }
    video.currentTime = time;
    video.scrollIntoView({ block: "center", behavior: "smooth" });
    playbackStatus.textContent = `已跳转至 ${points(time)} 秒。`;
    video.play().catch(() => { playbackStatus.textContent = `已定位至 ${points(time)} 秒，请手动点击播放。`; });
  }

  video.addEventListener("loadedmetadata", () => {
    if (pendingSeek === undefined) return;
    const time = pendingSeek;
    pendingSeek = undefined;
    seek(time);
  });
  video.addEventListener("error", () => {
    if (video.hasAttribute("src")) playbackStatus.textContent = "无法读取录像，请检查文件格式。";
  });
  get("recording-file").addEventListener("change", (event) => {
    const file = event.target.files[0];
    if (!file) return;
    const source = URL.createObjectURL(file);
    setRecording(source, file.name);
    objectURL = source;
  });

  function drawCharts(score, axes) {
    if (!window.echarts) return;
    radar ??= window.echarts.init(get("radar-chart"));
    segmentChart ??= window.echarts.init(get("segment-chart"));
    const validAxes = axes.filter(([key]) => score.dimensions[key]?.score != null);
    const values = validAxes.map(([key]) => score.dimensions[key].score);
    get("radar-title").textContent = values.length === 5 ? "五维雷达" : `有效维度评分（${values.length}/${axes.length}）`;
    get("radar-chart").setAttribute("aria-label", get("radar-title").textContent);
    const usedLabels = new Map();
    const segmentLabels = new Map(score.segments.map((result) => {
      const label = segmentLabel(result);
      const ordinal = (usedLabels.get(label) ?? 0) + 1;
      usedLabels.set(label, ordinal);
      return [result.segment.id, ordinal > 1 ? `${label} · ${ordinal}` : label];
    }));
    radar.setOption({
      animation: false,
      color: ["#2866b3"],
      radar: { radius: "58%", indicator: (values.length >= 3 ? validAxes : axes).map(([, label]) => ({ name: label, max: 100 })) },
      series: values.length >= 3
        ? [{ type: "radar", data: [{ value: values, name: "整场" }], areaStyle: { opacity: .22 } }]
        : [],
      graphic: values.length < axes.length
        ? [{ type: "text", left: "center", bottom: 4, style: { text: values.length >= 3 ? "仅展示有评分的维度" : "有效维度不足三项，请查看分数明细" } }]
        : [],
    }, { notMerge: true });
    segmentChart.setOption({
      animation: false,
      aria: { enabled: true },
      tooltip: { trigger: "axis", renderMode: "richText", formatter: ([bar]) =>
        bar ? `${segmentLabels.get(bar.name)} · ${points(bar.value)}` : "" },
      grid: { top: 18, bottom: 45, left: 42, right: 12 },
      xAxis: { type: "category", data: [...segmentLabels.keys()], axisLabel: {
        hideOverlap: true, formatter: (id) => segmentLabels.get(id),
      } },
      yAxis: { type: "value", min: 0, max: 100 },
      dataZoom: score.segments.length > 12 ? [{ type: "inside", startValue: 0, endValue: 11 }] : [],
      series: [{ type: "bar", barMaxWidth: 56, itemStyle: { color: "#227a73", borderRadius: [4, 4, 0, 0] },
        data: score.segments.map((segment) => segment.overall_score) }],
    }, { notMerge: true });
    segmentChart.off("click");
    segmentChart.on("click", ({ dataIndex }) => {
      const segment = score.segments[dataIndex]?.segment;
      if (segment) { showReference(segment); seek(segment.start_s); }
    });
    radar.resize();
    segmentChart.resize();
  }

  const resizer = new ResizeObserver(() => {
    if (get("report-results").hidden) return;
    radar?.resize();
    segmentChart?.resize();
  });
  resizer.observe(get("radar-chart"));
  resizer.observe(get("segment-chart"));

  function renderReport(report) {
    const { score, advice, timeline, dimension_labels } = report;
    const axes = Object.entries(dimension_labels ?? {});
    get("report-results").hidden = false;
    get("report-source").textContent = report.source === "openai" ? "本地规则 + 外部补充建议" : "本地规则";
    get("report-total").textContent = `整场行为分 ${points(score.overall_score)} · ${score.scored_dimensions}/${axes.length} 维有评分`;
    const commentaryOnly = score.segments.length > 0 && score.segments.every(item => item.segment.split_method === "commentary");
    if (commentaryOnly) get("report-total").textContent = "整场为疑似教师点评 · 不计学生分数";
    else if (score.subject_pending)
      get("report-total").textContent = "多人录像 · 画面主体待核对，暂不计算个人总分";
    else if (score.overall_score == null && score.scored_dimensions > 0)
      get("report-total").textContent = `仅 ${score.scored_dimensions}/${axes.length} 维有效 · 暂不计算整场综合分`;
    else if (score.confidence) get("report-total").textContent += " · 评分可信度 " + score.confidence;
    drawCharts(score, axes);

    const axisValues = get("axis-values");
    axisValues.replaceChildren();
    for (const [key, label] of axes) {
      const axis = score.dimensions[key];
      const reason = axis?.score == null ? "（未计入总分）" : "";
      const level = axis?.confidence ? " · 可信度 " + axis.confidence : "";
      add(axisValues, "span", `${label} ${points(axis?.score)}${reason} · 有效覆盖 ${Math.round((axis?.coverage ?? 0) * 100)}%${level}`);
    }
    const timelineList = get("timeline");
    timelineList.replaceChildren();
    const segments = new Map(score.segments.map((item) => [item.segment.id, item.segment]));
    showReference(score.segments[0]?.segment);
    for (const event of timeline) {
      const button = add(add(timelineList, "li", ""), "button", "", "secondary");
      button.type = "button";
      if (event.snapshot_jpeg) {
        const thumb = add(button, "img", "");
        thumb.src = "data:image/jpeg;base64," + event.snapshot_jpeg;
        thumb.alt = "事件抓拍";
        thumb.loading = "lazy";
      }
      if (event.pause_key) {
        const select = add(button.parentElement, "select", "");
        select.dataset.pauseKey = event.pause_key;
        select.dataset.segment = event.segment_id;
        select.setAttribute("aria-label", `确认 ${points(event.time_s)} 秒的停顿类型`);
        for (const role of ["", "倾听", "思考", "发言中断"])
          add(select, "option", role || "自动判断").value = role;
        select.value = segments.get(event.segment_id)?.pause_roles?.[event.pause_key] || "";
      }
      const interval = event.end_s == null ? points(event.time_s) : `${points(event.time_s)}–${points(event.end_s)}`;
      add(button, "span", `${interval} 秒`, "event-time");
      add(button, "span", event.label);
      button.addEventListener("click", () => {
        showReference(segments.get(event.segment_id), event);
        seek(event.time_s);
      });
    }

    const sections = get("review-advice");
    const questions = get("report-questions");
    sections.replaceChildren();
    questions.replaceChildren();
    for (const block of advice.segments) {
      const section = add(sections, "section", "", "advice-group");
      add(section, "h3", name(segments.get(block.segment_id)));
      const part = segments.get(block.segment_id);
      const row = score.segments.find(s => s.segment.id === block.segment_id);
      if (row && Object.keys(row.breakdown || {}).length) {
        const detail=add(section,"details","");
        add(detail,"summary","查看各项加减分和语音指标");
        for (const [key,text] of Object.entries(row.breakdown))
          add(detail,"p",dimension_labels[key]+" · "+text);
      }
      for (const text of row?.content_checks || []) add(section,"p","内容核对 · "+text,"hint");
      if (part?.speaker_turns?.some(t => t.role === "考生" && t.lip_evidence === "口部活动较少"))
        add(section, "p", "部分回答有声音但画面中口部活动较少，请回放核对发言角色。", "hint");
      if (score.segments.find(s => s.segment.id === block.segment_id)?.subject_pending)
        add(section, "p", "画面主体待核对。回放后可在“修正角色与转写”中确认镜头是否始终对准答辩人。", "hint");
      if (part?.split_method) {
        const details = add(section, "details", "");
        const heading = part.split_method === "commentary" ? "查看教师点评转写" :
          part.speaker_turns ? "核对说话人和本地转写" : "核对本地转写（混合音轨）";
        add(details, "summary", heading);
        details.open = part.split_method === "commentary";
        if (part.prompt_text) add(details, "p", "候选题干 · " + part.prompt_text);
        add(details, "p", part.answer_text || "没有可用的后续转写");
        for (const turn of part.speaker_turns || []) {
          const speaker = turn.speaker_id ? " · 声音 " + turn.speaker_id : "";
          const jump = add(details, "button", `${points(turn.start_s)}–${points(turn.end_s)} 秒 · ${turn.role}${speaker}`, "secondary");
          jump.type = "button";
          if (turn.lip_evidence)
            jump.textContent += ` · ${turn.lip_evidence}（口部可测 ${Math.round(turn.lip_coverage*100)}%）`;
          jump.addEventListener("click", () => seek(turn.start_s));
          if (turn.text) add(details, "p", turn.text);
        }
        if (get("transcript-dialog")) {
          const edit = add(details, "button", (part.speaker_turns ? "修正角色与转写" : "修正转写") +
            (part.split_method!=="commentary" ? " / 内容评分" : ""), "secondary");
          edit.type = "button";
          edit.dataset.transcript = part.id;
        }
      }
      if (block.observations?.length) add(section, "p", block.observations.join(" · "), "hint");
      const list = add(section, "ul", "", "questions");
      for (const item of block.diagnostics) {
        const li = add(list, "li", "");
        add(li, "strong", item.evidence);
        add(li, "p", item.action);
      }
    }
    const timeOnly = score.segments.every(item => item.segment.time_window);
    get("report-questions-title").textContent = timeOnly ? "如何核对录像" : advice.questions.length ? "本地追问题单" : "面试题目";
    if (timeOnly) {
      if (!commentaryOnly)
        add(questions,"li","V13 从 70 分起算，扣除行为问题后按证据最多加 30 分。加分按有效时长（10 秒）和覆盖率（80%）逐步生效。权重为"+
          Object.entries(score.weights).map(([k,v])=>dimension_labels[k]+" "+v+"%").join("、")+"，再按覆盖率调整。内容核对不计入行为分。");
      if (score.segments.some(s => s.segment.speaker_turns?.some(t => t.lip_evidence)))
        add(questions, "li", "口型提示对比开合变化和声音强弱，仅辅助回放核对。遮挡、旁白或音画延迟可能干扰结果，不据此认定身份或扣分。");
      if (!commentaryOnly) add(questions, "li", "录像按各维度有效覆盖率加权。自动分段录像不足三维时仅供分项参考。");
      if (score.dimensions.speech?.signals?.includes("rhythm_proxy"))
        add(questions, "li", "长回答的语音节奏参考公开演讲评分校准，使用发声、停顿与转写中的填充词估计，不能代替教师评分。");
      add(questions, "li", "可信度反映有效时长、覆盖率和角色区分情况。声音编号只在当前录像中有效，同一角色可对应多个声音。");
      const method = score.segments[0]?.segment.split_method;
      const explanations = {
        projection: "按投影画面变化估计分段。请核对动画和实际翻页，远景或多人画面中还需确认识别对象。",
        commentary: "本段为疑似教师点评，仅保留转写，未纳入学生评分。",
        defense: "按评委提问和答辩人回答分段，声音编号由系统估计。",
        prompt: "按提问线索估计分界。",
        speech: "按时间和语音边界分段。"
      };
      add(questions, "li", (explanations[method] || "按时间分段。") + "点击柱状图或时间轴，回放对应位置。");
      if (method) add(questions, "li", "内容建议根据题干词和表达线索生成，不判断事实正误，也不计入五维评分。");
      add(questions, "li", "视线和表情来自可见动作估计。请结合遮挡、机位和有效覆盖率检查。");
      add(questions, "li", score.segments.some(row => row.segment.speaker_turns)
        ? "点击时间回放。自动区分角色后，五维只统计考生回答区间，保留同轮内停顿。回答不足 3 秒不评分。请核对短句和重叠发言。"
        : "语音使用混合音轨，配乐和旁白可能影响停顿判断。");
    }
    for (const question of advice.questions) add(questions, "li", question.prompt);
    renderQuestions("custom-review-section", "custom-review-list", advice.practice_questions ?? []);
    renderQuestions("external-question-section", "external-question-list", advice.enhanced_questions ?? []);
  }

  function renderQuestions(section, list, questions) {
    const target = get(list);
    target.replaceChildren();
    for (const question of questions) add(target, "li", question.prompt);
    get(section).hidden = questions.length === 0;
  }

  return { renderReport, setRecording };
}
