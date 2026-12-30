const byId = (id) => document.getElementById(id);
const data = byId("session-data");
const loadButton = byId("load-sample");
const calculateButton = byId("calculate");

async function request(path, options) {
  const response = await fetch(`/api/week2/${path}`, options);
  const body = await response.json();
  if (!response.ok) {
    if (typeof body.detail === "string") throw new Error(body.detail);
    const issue = body.detail?.[0];
    const field = issue?.loc?.slice(1).join(".");
    throw new Error(`采样结构有误${field ? `（${field}）` : ""}。${issue?.msg ?? "请检查输入。"}`);
  }
  return body;
}

function add(parent, tag, value, className) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  node.textContent = value;
  parent.append(node);
  return node;
}

const number = (value) => value == null ? "—" : value.toFixed(1);
const segmentName = (segment) => {
  const unit = segment.kind === "slide" ? "页" : "题";
  return `第 ${segment.index} ${unit}${segment.title ? ` · ${segment.title}` : ""}`;
};

function render({ dimension_labels, score, advice }) {
  const table = byId("score-table");
  table.replaceChildren();
  const axes = Object.entries(dimension_labels);
  const header = table.createTHead().insertRow();
  for (const label of ["分段", "综合分", ...axes.map(([, label]) => label)]) {
    add(header, "th", label).scope = "col";
  }
  const rows = table.createTBody();
  for (const result of [score, ...score.segments]) {
    const row = rows.insertRow();
    add(row, "th", result.segment ? segmentName(result.segment) : "整场").scope = "row";
    add(row, "td", number(result.overall_score));
    for (const [key] of axes) {
      const axis = result.dimensions[key];
      const cell = add(row, "td", number(axis.score));
      add(cell, "span", `(${Math.round(axis.coverage * 100)}%)`, "coverage");
    }
  }
  byId("overall").textContent = `整场综合 ${number(score.overall_score)} · ${score.scored_dimensions}/5 维有评分`;

  const diagnosticBox = byId("diagnostics");
  diagnosticBox.replaceChildren();
  const names = new Map(score.segments.map(({ segment }) => [segment.id, segmentName(segment)]));
  for (const block of advice.segments) {
    const section = add(diagnosticBox, "div", "", "segment-advice");
    add(section, "h3", names.get(block.segment_id));
    if (block.observations?.length) add(section, "p", block.observations.join(" · "));
    const list = add(section, "ul", "");
    for (const item of block.diagnostics) {
      const entry = add(list, "li", "");
      add(entry, "strong", item.evidence);
      add(entry, "p", item.action);
      if (item.time_range) {
        const { start_s, end_s } = item.time_range;
        add(entry, "p", `录像位置 ${number(start_s)}–${number(end_s)} 秒`);
      }
    }
  }

  const questions = byId("questions");
  questions.replaceChildren();
  for (const question of advice.questions) add(questions, "li", question.prompt);
  byId("results").hidden = false;
}

async function evaluate() {
  let session;
  try {
    session = JSON.parse(data.value);
  } catch {
    throw new Error("请先载入样例，或粘贴格式正确的采样 JSON。");
  }
  const result = await request("evaluate", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(session),
  });
  render(result);
  return result.score.segments.length;
}

async function run(operation) {
  const status = byId("review-status");
  status.className = "status";
  status.textContent = "正在本机处理评分数据…";
  loadButton.disabled = calculateButton.disabled = true;
  byId("results").hidden = true;
  try {
    status.textContent = await operation();
    status.className = "status success";
  } catch (error) {
    status.textContent = error.message;
    status.className = "status error";
  } finally {
    loadButton.disabled = calculateButton.disabled = false;
  }
}

function loadSample() {
  return run(async () => {
    const category = byId("scenario").value;
    const mode = category === "defense" ? "presentation" : "interview";
    const sample = await request(`sample/${mode}`);
    sample.category = category;
    data.value = JSON.stringify(sample, null, 2);
    return `合成样例已评分，共 ${await evaluate()} 段。`;
  });
}

loadButton.addEventListener("click", loadSample);
calculateButton.addEventListener("click", () => run(async () => `评分完成，共 ${await evaluate()} 段。`));
loadSample();
