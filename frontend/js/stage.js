"use strict";
const $ = id => document.getElementById(id);
const form = $("form"), fields = form.elements;
const isTalk = () => fields.mode.value === "presentation";
const historyKey = "stagelens.practice.history";
function historyItems() {
  try { return JSON.parse(localStorage.getItem(historyKey) || "[]"); }
  catch { return []; }
}
function remember(item) {
  try { localStorage.setItem(historyKey, JSON.stringify([item, ...historyItems()].slice(0, 5))); }
  catch { /* 存储不可用时仍可通过复盘地址访问 */ }
}
function renderHistory() {
  const box = $("recent");
  box.textContent = "还没有练习记录，完成演练后可在这里回看。";
  for (const item of historyItems()) {
    if (!/^[a-f0-9]{32}$/.test(item.id)) continue;
    if (!box.children.length) box.textContent = "";
    const a = document.createElement("a");
    a.href = "/week3?session=" + item.id;
    a.textContent = item.name;
    const time = document.createElement("small");
    time.textContent = item.time + " ↗";
    a.append(time);
    box.append(a);
  }
}
renderHistory();
function updateFile() {
  const f = $("file").files[0];
  $("filename").textContent = f ? f.name : isTalk() ? "上传 PDF / PPTX" : "上传 PDF";
  $("clearFile").hidden = !f;
}
function updateMode() {
  const talk = isTalk();
  $("interview").disabled = $("interview").hidden = talk;
  $("custom").hidden = fields.questions.disabled = talk;
  $("pptNote").hidden = !talk;
  $("fileLabel").textContent = talk ? "演示文稿（必填）" : "个人简历（选填）";
  $("file").accept = talk ? ".pdf,.pptx" : ".pdf";
  $("file").required = talk;
  $("file").value = "";
  $("error").textContent = "";
  updateFile();
}
form.querySelectorAll('[name="mode"]').forEach(el => el.onchange = updateMode);
$("file").onchange = updateFile;
$("clearFile").onclick = () => { $("file").value = ""; updateFile(); };
updateMode();
if (new URLSearchParams(location.search).get("from") === "questions") {
  try {
    const saved = JSON.parse(sessionStorage.getItem("stagelens.custom-question-set"));
    fields.questions.value = saved.questions.join("\n");
    fields.interview_type.value = {technical:"tech",hr:"hr",postgraduate:"grad"}[saved.category] || "tech";
    $("custom").open = true;
  } catch { $("error").textContent = "未找到题单，请重新生成或手动填写。"; }
}
let ws, hud, sid, segments, current = -1, running = false, finishing = false, preview = false;
const message = text => { $("stageError").textContent = text; };
async function post(url, data) {
  const res = await fetch(url, {method:"POST",body:data});
  const result = await res.json();
  if (!res.ok) throw Error(typeof result.detail === "string" ? result.detail : "提交失败，请检查文件或题单。");
  return result;
}
function send(action, options={}) {
  if (ws?.readyState !== WebSocket.OPEN) return message("连接已关闭，请重新进入演练台。");
  message("");
  ws.send(JSON.stringify({action,...options}));
}
function showSegment(index) {
  current = index;
  const seg = segments[index];
  $("counter").textContent = (seg.image_url ? "课件" : seg.label.startsWith("QA") ? "追问" : "面试题") +
    "  " + (index+1) + " / " + segments.length;
  $("progress").max = segments.length;
  $("progress").value = index+1;
  $("slide").hidden = !seg.image_url;
  if (seg.image_url) $("slide").src = seg.image_url;
  $("question").textContent = seg.image_url ? "第 " + (index+1) + " 页 · 点击课件放大" : seg.text;
  $("prev").disabled = !index;
  $("prev").textContent = isTalk() ? "上一段" : "上一题";
  $("next").textContent = isTalk() ? "下一段" : "下一题";
  $("next").disabled = index === segments.length-1;
  $("qa").hidden = !isTalk() || segments.some(s => s.label.startsWith("QA"));
}
$("slide").onclick = () => window.open($("slide").src, "_blank", "noopener");
function tick(s) {
  if (s.error) return message(s.error);
  const ready = s.phase === "ready", collecting = s.phase === "calibrating";
  running = s.phase === "running";
  if (s.segment_index !== current) showSegment(s.segment_index);
  $("stage").classList.toggle("running", running);
  $("start").disabled = $("calibrate").disabled = !ready;
  $("actions").hidden = running || finishing;
  $("running").hidden = !running && !finishing;
  $("heading").textContent = running ? (isTalk() ? "汇报答辩" : "模拟面试") : "准备演练";
  $("phase").textContent = finishing ? "正在生成复盘…" : running ? "演练中 · 本地无声录像" :
    collecting ? "正在采集个人基线…" : s.calibration?.status === "completed" ? "校准完成，可以开始。" :
    s.calibration?.status === "failed" ? "校准失败，可重试或直接练习。" : "建议先校准摄像头，也可直接开始。";
  if (!preview && (collecting || running || s.calibration)) {
    preview = true;
    $("feed").src = "/api/video/feed?overlay=true";
  }
  if (s.warnings.includes("摄像头不可用")) {
    $("feed").hidden = true;
    $("cover").textContent = "未获取画面，可继续计时练习";
  }
  hud.handleSocketMessage(s);
  $("warning").textContent = [s.hud_alert?.message,...s.warnings].filter(Boolean).join(" · ");
  $("mic").value = s.audio.rms || 0;
  $("pause").textContent = s.audio.speech_ratio == null ? "—" : s.audio.long_pause_count + " 次";
  $("tilt").textContent = s.body?.posture_tilt_deg == null ? "—" : s.body.posture_tilt_deg.toFixed(1)+"°";
  const t = Math.floor(s.timestamp);
  $("clock").textContent = [Math.floor(t/60),t%60].map(v=>String(v).padStart(2,"0")).join(":");
  $("clock").style.color = t >= Number($("duration").value) ? "#c45325" : "";
}
$("feed").onload = () => { $("feed").hidden = false; };
$("feed").onerror = () => { $("feed").hidden = true; $("cover").textContent = "预览不可用，请检查设备"; };
form.onsubmit = async e => {
  e.preventDefault();
  $("error").textContent = "";
  $("prepare").disabled = true;
  try {
    const data = new FormData(form);
    const file = $("file").files[0];
    if (file && file.size > 30000000) throw Error("请使用 30 MB 以内的文件。");
    if (file) data.set("file",file);
    const result = await post("/api/session/init",data);
    sid = result.session_id;
    segments = result.segments;
    showSegment(0);
    $("setup").hidden = true;
    $("stage").hidden = false;
    window.scrollTo(0,0);
    message(result.notice || "");
    hud = new CalibrationHUD({container:$("camera"),onRequestStart:()=>send("start_calibrate")});
    ws = new WebSocket((location.protocol === "https:" ? "wss://" : "ws://")+location.host+"/ws/session/"+sid);
    ws.onmessage = event => tick(JSON.parse(event.data));
    ws.onclose = () => {
      if (!finishing) {
        message(running ? "连接中断，可点击结束生成已有记录的复盘。" : "连接中断，请返回重新进入。");
        $("start").disabled = $("calibrate").disabled = true;
      }
    };
  } catch (err) { $("error").textContent = err.message; }
  finally { $("prepare").disabled = false; }
};
$("calibrate").onclick = () => send("start_calibrate");
$("start").onclick = () => {
  hud.closeCalibrationModal();
  send("start_session",{target_duration:Number($("duration").value)});
};
$("cancel").onclick = () => location.assign("/");
const move = i => send("switch_segment",{segment_index:i});
$("next").onclick = () => move(current+1);
$("prev").onclick = () => move(current-1);
$("qa").onclick = async () => {
  $("qa").disabled = true;
  try {
    const data = await post("/api/session/"+sid+"/qa");
    const first = segments.length;
    segments.push(...data.segments);
    move(first);
    message(data.notice || "");
  } catch (err) { message(err.message); }
  finally { $("qa").disabled = false; }
};
$("finish").onclick = async () => {
  if (finishing) return;
  finishing = true;
  $("finish").disabled = true;
  $("finish").textContent = "正在生成复盘…";
  try {
    await post("/api/session/"+sid+"/finish");
    remember({id:sid,name:isTalk() ? "汇报答辩" : {tech:"技术面",hr:"HR 面",grad:"保研复试"}[fields.interview_type.value],
      time:new Date().toLocaleString("zh-CN",{month:"numeric",day:"numeric",hour:"2-digit",minute:"2-digit"})});
    running = false;
    location.assign("/week3?session="+sid);
  } catch (err) {
    finishing = false;
    $("finish").disabled = false;
    $("finish").textContent = "重试生成复盘";
    message(err.message);
  }
};
window.addEventListener("beforeunload", e => {
  if (running && !finishing) { e.preventDefault(); e.returnValue = true; }
});
window.addEventListener("pagehide",()=>ws?.close());
window.addEventListener("pageshow",e=>{if(e.persisted && sid) location.reload();});
