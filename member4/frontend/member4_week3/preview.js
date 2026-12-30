import { createReportView } from "/js/report.js?v=video13solo";
import { fetchJSON, jsonRequest, mountAISettings } from "/js/settings.js";

const get = (id) => document.getElementById(id);
const reportData = get("report-data");
const editor = get("review-custom-questions");
const scene = get("scene");
const status = get("report-status");
const video = get("recording");
const loadButton = get("load-demo");
const scoreButtons = [get("local-review"), get("external-review")];
const exportButtons = [...document.querySelectorAll("[data-export]")];
const { renderReport, setRecording } = createReportView();
const demoVideo = "/review-assets/demo.webm";
const endpoint = "/api/reports";
let currentReport;
const overrideQuestions = get("override-questions");
let transferredKeywords = [];
let usingSample = false;
let revision = 0;
let busy = false;

const lines = (value) => value.split(/\r?\n/).map((line) => line.trim()).filter(Boolean);

const originLabel = get("data-origin");
const recording = get("recording-file");
const playOnly = get("play-only");
const progress = get("video-progress");
let sourceType = "";
let sourceName = "";
let expectedDuration;
function setOrigin(type, name, duration) {
  sourceType = type;
  sourceName = name;
  expectedDuration = duration;
  updateOrigin();
}
function updateOrigin() {
  originLabel.dataset.type = sourceType;
  const labels = {live:"实时演练", sample:"合成样例", video:"本机录像分析", manual:"导入或编辑的采样"};
  const lines = [labels[sourceType] || "未载入采样", sourceName];
  if (expectedDuration) lines.push(`采样时长 ${expectedDuration.toFixed(1)} 秒`);
  if (sourceType === "live") lines.push(get("playback-status").textContent);
  else if (recording.files.length && video.error) lines.push("浏览器无法播放，可查看分析结果");
  else if (recording.files.length && Number.isFinite(video.duration)) {
    lines.push(`录像 ${video.duration.toFixed(1)} 秒`);
    if (expectedDuration) lines.push(Math.abs(video.duration-expectedDuration) > 1
      ? "⚠ 时长不符，请核对采样和录像" : sourceType === "video" && sourceName === recording.files[0].name
        ? "时长相符" : "时长相近，请确认来自同一录像");
  } else if (!recording.files.length && sourceType && sourceType !== "sample") lines.push("未关联回放");
  originLabel.textContent = lines.filter(Boolean).join(" · ");
}
function durationOf(payload) {
  const segments = (payload.session ?? payload).segments;
  return Number(payload.recording_duration_s || segments?.at(-1)?.end_s) || undefined;
}
async function analyzeVideo(file) {
  const id = crypto.randomUUID();
  let url = endpoint + "/video/" + id;
  const slides = get("video-slides").files[0];
  if (slides) {
    status.textContent = "正在本机解析课件…";
    const deck = new FormData();
    deck.append("file", slides);
    const preview = await fetchJSON("/api/documents/courseware", {method:"POST",body:deck});
    url += "?courseware=" + encodeURIComponent(preview.id);
  }
  const form = new FormData();
  form.append("file", file);
  progress.hidden = false;
  progress.value = 0;
  const poll = setInterval(async () => {
    try {
      const state = await fetchJSON(url);
      if (state.percent >= progress.value && !progress.hidden && busy) {
        progress.value = state.percent;
        status.textContent = state.message + " · " + state.percent + "%";
      }
    } catch { /* 上传请求负责显示最终错误 */ }
  }, 1500);
  try {
    const response = await fetch(url, {method:"POST", body:form})
      .catch(() => { throw new Error("与本地分析服务断开，请检查服务后重试。"); });
    const data = await response.json().catch(() => null);
    if (!response.ok || !data?.payload) throw new Error(typeof data?.detail === "string" ? data.detail : "录像分析失败，请检查文件和本机服务。");
    reportData.value = JSON.stringify(data.payload);
    setOrigin("video", file.name, durationOf(data.payload));
    const summary = await generate(false);
    return [summary, ...data.notes, "请核对分段与转写。视线与表情是动作估计，背景声可能影响语音判定。"].join(" ");
  } finally {
    clearInterval(poll);
    progress.hidden = true;
  }
}

function refreshControls() {
  for (const control of [recording, playOnly, reportData, editor, overrideQuestions, get("session-file"), get("video-slides"),
      get("clear-recording"), get("share-review-context"), get("review-context-keywords"), get("review-context-topics")]) control.disabled = busy;
  updateOrigin();
  const hasData = Boolean(reportData.value.trim());
  const hasFile = Boolean(get("recording-file").files.length);
  get("clear-recording").hidden = !hasFile;
  loadButton.disabled = scene.disabled = busy;
  for (const button of scoreButtons) {
    button.hidden = !hasData;
    button.disabled = busy || !hasData || (hasFile && video.readyState < 1 && !video.error);
  }
  for (const button of exportButtons) button.disabled = busy || !currentReport;
  get("save-session").hidden = !currentReport?.score.segments.some(item => item.segment.time_window);
}

get("save-session").addEventListener("click", () => {
  if (busy || !currentReport) return;
  const target = URL.createObjectURL(new Blob([reportData.value], {type:"application/json"}));
  const link = document.createElement("a");
  link.href = target;
  link.download = "StageLens-录像采样与标注.json";
  link.click();
  setTimeout(() => URL.revokeObjectURL(target), 1000);
  status.textContent = "已请求下载。文件可能包含转写、抓拍和停顿标注，可在采样区重新导入。";
});

function invalidateReport() {
  currentReport = undefined;
  video.pause();
  get("report-results").hidden = true;
  refreshControls();
}

function inputsChanged() {
  const hadReport = Boolean(currentReport);
  revision += 1;
  invalidateReport();
  if (hadReport) {
    status.className = "status";
    status.textContent = "数据已修改，请重新生成复盘后导出。";
  }
}

editor.addEventListener("input", () => {
  overrideQuestions.checked = Boolean(editor.value.trim());
  inputsChanged();
});
overrideQuestions.addEventListener("change", inputsChanged);
get("session-file").addEventListener("change", async (event) => {
  const file = event.target.files[0];
  if (!file) return;
  event.target.value = "";
  const before = ++revision;
  try {
    const content = await file.text();
    if (before !== revision) return;
    const data = JSON.parse(content);
    const session = data?.session ?? data;
    if (!Array.isArray(session?.segments) || !session.segments.length) throw new Error();
    reportData.value = content;
    reportData.dispatchEvent(new Event("input"));
    setOrigin("manual", file.name, durationOf(data));
    status.className = "status";
    status.textContent = `已导入 ${session.segments.length} 段采样，请核对录像后生成复盘。`;
  } catch {
    if (before !== revision) return;
    status.className = "status error";
    status.textContent = "无法导入，请选择包含分段的采样 JSON。当前数据已保留。";
  }
});
reportData.addEventListener("input", () => {
  let duration;
  try { duration = durationOf(JSON.parse(reportData.value)); } catch {}
  setOrigin(reportData.value.trim() ? "manual" : "", "", duration);
  if (video.getAttribute("src") === demoVideo) setRecording(null, "请选择与采样对应的本地录像。");
  usingSample = false;
  inputsChanged();
});
video.addEventListener("loadedmetadata", refreshControls);
video.addEventListener("error", () => {
  refreshControls();
  if (busy || sourceType === "video") return;
  if (get("recording-file").files.length) {
    status.textContent = "无法读取录像，请更换或移除录像后再试。";
    status.className = "status error";
  }
});
get("clear-recording").addEventListener("click", () => {
  get("recording-file").value = "";
  setRecording(null, "已移除本地录像，可单独使用采样数据复盘。");
  inputsChanged();
  status.textContent = "已移除本地录像。";
  status.className = "status";
});
get("recording-file").addEventListener("change", () => {
  if (!get("recording-file").files.length) return;
  const file = recording.files[0];
  if (!playOnly.checked) {
    if (file.size > 1024 ** 3) {
      recording.value = "";
      setRecording(null, "请选择 1 GiB 以内的录像。");
      inputsChanged();
      status.textContent = "录像超过 1 GiB，请压缩或分段上传。";
      status.className = "status error";
      return;
    }
    usingSample = false;
    reportData.value = "";
    overrideQuestions.checked = false;
    setOrigin("", file.name);
    run(() => analyzeVideo(file), "正在将录像传给本机分析服务…");
    return;
  }
  if (usingSample) {
    setOrigin("sample", "样例采样配本地录像", 16);
  } else if (sourceType === "video") {
    setOrigin("manual", sourceName, expectedDuration);
  }
  usingSample = false;
  inputsChanged();
  status.className = "status";
  status.textContent = "已选择本地录像，请确认采样时间与录像一致后生成复盘。";
});
for (const id of ["share-review-context", "review-context-keywords", "review-context-topics"]) {
  get(id).addEventListener("input", inputsChanged);
}

async function generate(useExternal) {
  const scoringRevision = revision;
  let payload;
  try {
    payload = JSON.parse(reportData.value);
    if (!payload || typeof payload !== "object" || Array.isArray(payload)) throw new SyntaxError();
  } catch {
    throw new Error("请选择样例或粘贴有效的采样 JSON。");
  }
  const session = payload.session ?? payload;
  if (!session.segments?.[0]?.time_window && session.mode === "interview" && overrideQuestions.checked) {
    if (transferredKeywords.length || usingSample) session.resume_keywords = transferredKeywords;
    session.custom_questions = lines(editor.value);
    if (!session.custom_questions.length) throw new Error("请填写面试题目，或取消勾选覆盖题单。");
    if (usingSample && session.custom_questions.length === 1) {
      session.segments = session.segments.filter((segment) => segment.index === 1);
      if (session.recording) {
        const id = session.segments[0].id;
        session.recording.frames = session.recording.frames.filter((frame) => frame.segment_id === id);
        session.recording.audio_summaries = { [id]: session.recording.audio_summaries[id] };
      }
      payload.events = payload.events.filter((event) => event.time_s < session.segments[0].end_s);
    }
  }
  const request = { session, events: payload.events ?? [], captures: payload.captures ?? {}, use_external: useExternal };
  if (sourceType !== "video" && get("recording-file").files.length && video.error) throw new Error("请更换或移除无法读取的录像。");
  if (get("recording-file").files.length && Number.isFinite(video.duration) && video.duration > 0) {
    request.recording_duration_s = sourceType === "video" ? Math.max(video.duration, payload.recording_duration_s) : video.duration;
  } else if (payload.recording_duration_s != null) request.recording_duration_s = payload.recording_duration_s;
  else if (Number.isFinite(video.duration) && video.duration > 0) request.recording_duration_s = video.duration;
  if (useExternal && get("share-review-context").checked) {
    request.external_context = {
      keywords: lines(get("review-context-keywords").value), topics: lines(get("review-context-topics").value),
    };
  }
  const report = await fetchJSON(`${endpoint}/review`, jsonRequest("POST", request));
  if (scoringRevision !== revision) return "评分期间数据已变更，请重新生成复盘。";
  renderReport(report);
  get("report-source").textContent += " · " + originLabel.textContent;
  currentReport = report;
  const summary = report.notice || `复盘已生成，共 ${report.score.segments.length} 段。`;
  return summary;
}

async function run(operation, text) {
  revision += 1;
  busy = true;
  invalidateReport();
  status.className = "status";
  status.textContent = text;
  try {
    status.textContent = await operation();
    status.className = "status success";
  } catch (error) {
    status.textContent = error.message;
    status.className = "status error";
  } finally {
    busy = false;
    refreshControls();
  }
}

function demo() {
  if ((recording.files.length || (!usingSample && reportData.value.trim())) &&
      !confirm("载入合成样例会替换当前采样、录像和复盘。确定继续吗？")) return;
  return run(async () => {
    const loadingRevision = revision;
    const category = scene.value;
    const mode = category === "defense" ? "presentation" : "interview";
    const session = await fetchJSON(`/api/week2/sample/${mode}`);
    if (loadingRevision !== revision) return "载入样例期间输入已修改，已保留当前数据。";
    session.category = category;
    if (mode === "presentation") {
      for (const segment of session.segments) segment.page_image_url = `/review-assets/demo-slide-${segment.index}.png`;
    }
    const events = session.segments.length > 1 ? [{
      time_s: 9.5, label: "长停顿抓拍 · 合成样例", snapshot_url: "/review-assets/demo-frame.png",
    }] : [];
    reportData.value = JSON.stringify({ session, events, recording_duration_s: 16 }, null, 2);
    usingSample = true;
    setOrigin("sample", "演示录像", 16);
    get("recording-file").value = "";
    setRecording(demoVideo, "合成样例录像 · 16 秒");
    return generate(false);
  }, "正在载入并计算合成样例…");
}

loadButton.addEventListener("click", () => demo());
get("timeline").addEventListener("change", async event => {
  const select = event.target;
  if (busy || !select.dataset.pauseKey) return;
  await updateSegment(select.dataset.segment, segment => {
    segment.pause_roles ??= {};
    if (select.value) segment.pause_roles[select.dataset.pauseKey] = select.value;
    else delete segment.pause_roles[select.dataset.pauseKey];
  }, "timeline");
});

const transcriptDialog = get("transcript-dialog");
get("review-advice").addEventListener("click", event => {
  const id = event.target.dataset.transcript;
  if (busy || !id) return;
  const part = currentReport?.score.segments.find(row => row.segment.id === id)?.segment;
  if (!part?.split_method) return;
  transcriptDialog.dataset.segment = id;
  const fields = get("rating-fields");
  fields.replaceChildren();
  get("content-rating").hidden = part.split_method === "commentary";
  get("content-rating").open = Boolean(part.content_ratings);
  ["切题 30%", "逻辑 25%", "完整性 20%", "案例与依据 15%", "简洁 10%"].forEach((label,i)=>{
    const group=document.createElement("label"), input=document.createElement("input");
    group.textContent=label;
    Object.assign(input,{type:"number",min:"0",max:"100",step:"1",value:part.content_ratings?.[i]??""});
    group.append(input);
    fields.append(group);
  });
  const pending = currentReport.score.segments.find(row => row.segment.id === id)?.subject_pending;
  get("subject-check").hidden = !pending && !part.subject_confirmed;
  get("subject-confirmed").checked = Boolean(part.subject_confirmed);
  get("transcript-prompt").value = part.prompt_text || "";
  get("transcript-answer").value = part.answer_text || "";
  const list = get("speaker-list");
  list.replaceChildren();
  const synced = Boolean(part.speaker_turns?.length && part.speaker_turns.every(t => typeof t.text === "string"));
  get("transcript-prompt").readOnly = get("transcript-answer").readOnly = synced;
  get("speaker-help").textContent = synced
    ? "逐句修正角色或错字，下方题干和回答会同步更新。待核对的发言不计入回答。"
    : "旧采样没有逐句文字。更改角色后，请同步修正题干和回答。";
  function syncTurns() {
    const prompts = [], answers = [];
    for (const item of list.children) {
      const role = item.querySelector("select").value;
      const text = item.querySelector("textarea").value.trim();
      if (role === "考生") answers.push(text);
      else if (role === "提问方" && !answers.length) prompts.push(text);
    }
    get("transcript-prompt").value = prompts.filter(Boolean).join("，").slice(0,2000);
    get("transcript-answer").value = answers.filter(Boolean).join("，");
  }
  get("speaker-editor").hidden = !part.speaker_turns?.length;
  get("speaker-editor").open = synced;
  for (const turn of part.speaker_turns || []) {
    const label = document.createElement("label");
    label.textContent = `${turn.start_s.toFixed(1)}–${turn.end_s.toFixed(1)} 秒`;
    const select = document.createElement("select");
    for (const role of ["考生", "提问方", "待核对"]) select.add(new Option(role, role));
    select.value = turn.role;
    label.append(select);
    if (synced) {
      const field = document.createElement("textarea");
      field.value = turn.text;
      field.rows = 2;
      field.maxLength = 2000;
      field.setAttribute("aria-label", turn.start_s.toFixed(1) + " 秒的转写");
      select.addEventListener("change", syncTurns);
      field.addEventListener("input", syncTurns);
      label.append(field);
    }
    list.append(label);
  }
  transcriptDialog.showModal();
});
get("cancel-transcript").addEventListener("click", () => transcriptDialog.close());
get("transcript-form").addEventListener("submit", async event => {
  event.preventDefault();
  const values = [...get("rating-fields").querySelectorAll("input")].map(input=>input.value);
  if (values.some(Boolean) && !values.every(Boolean)) {
    get("content-rating").open=true;
    alert("请填全五项内容评分，或将五项全部留空。");
    return;
  }
  transcriptDialog.close();
  await updateSegment(transcriptDialog.dataset.segment, segment => {
    segment.content_ratings=values.every(Boolean)?values.map(Number):null;
    segment.subject_confirmed = get("subject-confirmed").checked;
    get("speaker-list").querySelectorAll("select").forEach((select, i) => {
      segment.speaker_turns[i].role = select.value;
      const field = select.parentElement.querySelector("textarea");
      if (field) segment.speaker_turns[i].text = field.value.trim();
    });
    segment.prompt_text = get("transcript-prompt").value.trim();
    segment.answer_text = get("transcript-answer").value.trim();
    if (segment.split_method === "prompt" || segment.split_method === "speech")
      segment.title = segment.prompt_text ? "已核对题干" : "已核对转写";
  }, "review-advice");
});

async function updateSegment(id, apply, target) {
  if (busy || !currentReport) return;
  const previousData = reportData.value;
  const previousReport = currentReport;
  const previousSource = get("report-source").textContent;
  const payload = JSON.parse(reportData.value);
  const segment = (payload.session ?? payload).segments.find(s => s.id === id);
  if (!segment?.time_window) return;
  apply(segment);
  reportData.value = JSON.stringify(payload);
  const top = get("timeline").scrollTop;
  await run(() => generate(false), "正在更新本地复盘…");
  if (!currentReport && previousReport) {
    reportData.value = previousData;
    currentReport = previousReport;
    renderReport(previousReport);
    get("report-source").textContent = previousSource;
    status.textContent += " 本次标注未保存，已恢复原报告。";
    refreshControls();
  }
  get("timeline").scrollTop = top;
  if (currentReport) get(target).scrollIntoView({block:"center"});
}
scene.addEventListener("change", () => {
  if (usingSample) {
    demo();
    return;
  }
  status.className = "status";
  status.textContent = reportData.value.trim()
    ? "已保留你编辑的采样 JSON，评分会按其中的场景计算。点击「载入样例」可切换到所选场景。"
    : "已选择场景，请载入样例或粘贴采样 JSON。";
});
get("local-review").addEventListener("click", () => run(() => generate(false), "正在生成本地复盘…"));
get("external-review").addEventListener("click", () => run(() => generate(true), "正在请求外部建议和追问…"));

for (const button of exportButtons) {
  button.addEventListener("click", async () => {
    if (!currentReport || busy) return;
    const snapshot = currentReport;
    const format = button.dataset.export;
    button.disabled = true;
    try {
      const response = await fetch(`${endpoint}/export/${format}`, jsonRequest("POST", snapshot))
        .catch(() => { throw new Error("导出时无法连接 StageLens，请检查本地服务后重试。"); });
      if (currentReport !== snapshot) return;
      if (!response.ok) throw new Error("导出失败，请重新生成复盘后再试。");
      const expected = format === "html" ? "text/html" : "text/markdown";
      if (response.headers.get("content-type")?.split(";")[0] !== expected ||
          !response.headers.get("content-disposition")?.startsWith("attachment")) {
        throw new Error("服务未返回有效的报告文件，请稍后重试。");
      }
      const file = await response.blob().catch(() => { throw new Error("下载中断，请重新导出。"); });
      if (currentReport !== snapshot) return;
      const target = URL.createObjectURL(file);
      const link = document.createElement("a");
      link.href = target;
      link.download = `StageLens-review.${format}`;
      link.click();
      setTimeout(() => URL.revokeObjectURL(target), 1000);
    } catch (error) {
      if (currentReport !== snapshot) return;
      status.textContent = error.message;
      status.className = "status error";
    } finally {
      refreshControls();
    }
  });
}

const dialog = get("ai-dialog");
const settings = mountAISettings(get("week3-ai-settings"));
get("open-settings").addEventListener("click", () => {
  dialog.showModal();
  settings.load();
});
dialog.addEventListener("close", settings.clearKey);
try {
  const saved = new URLSearchParams(location.search).get("from") === "questions"
    && JSON.parse(sessionStorage.getItem("stagelens.custom-question-set"));
  if (saved?.questions?.length) {
    transferredKeywords = saved.keywords ?? [];
    get("share-review-context").checked = false;
    get("review-context-keywords").value = transferredKeywords.slice(0, 12).join("\n");
    editor.value = saved.questions.join("\n");
    overrideQuestions.checked = true;
    scene.value = saved.category;
    get("manual-review-details").open = true;
  }
} catch { /* 浏览器可能关闭了会话储存，仍可直接手动填写。 */ }
status.textContent = overrideQuestions.checked
  ? "面试题单已载入。样例仅演示前两题。外部分享默认关闭，请先核对并脱敏关键词。"
  : "请选择录像开始自动分析，或使用下方样例体验。";
refreshControls();

const params = new URLSearchParams(location.search);
const liveId = params.get("session");
if (liveId || params.has("demo")) {
  document.body.classList.add("from-studio");
  if (liveId) {
    run(async () => {
      if (!/^[a-f0-9]{32}$/.test(liveId)) throw Error("无效的练习编号");
      const data = await fetchJSON("/api/session/" + liveId + "/review");
      reportData.value = JSON.stringify(data);
      setRecording(data.video_url, data.video_url ? "本次演练 · 无声录像" : "未采集到录像");
      get("playback-status").textContent = data.video_url ? "本次录像不含声音" : "本次练习未采集到录像";
      setOrigin("live", data.session.mode === "interview" ? "模拟面试" : "汇报答辩", durationOf(data));
      const summary = await generate(false);
      const notes = document.createElement("section");
      notes.className = "card";
      const title = document.createElement("h2");
      title.textContent = "时间与发声";
      notes.append(title);
      for (const row of data.rows) {
        const line = document.createElement("p");
        line.textContent = row.advice + (row.speech_ratio == null ? "" :
          " 发声占比 " + Math.round(100 * row.speech_ratio) + "% · 长停顿 " + row.long_pause_count + " 次");
        notes.append(line);
      }
      get("report-results").append(notes);
      return [summary, ...data.warnings].join(" · ");
    }, "正在生成本次演练的复盘…");
  } else {
    scene.value = "technical";
    demo();
  }
}
