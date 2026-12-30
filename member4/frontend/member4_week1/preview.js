import { fetchJSON, jsonRequest as jsonOptions, mountAISettings } from "/js/settings.js";

const byId = (id) => document.getElementById(id);

function status(id, message, state = "") {
  const element = byId(id);
  element.textContent = message;
  element.className = `status ${state}`.trim();
}

const request = (path, options) => fetchJSON(`/api/${path}`, options);

async function run(control, statusId, message, operation) {
  control.disabled = true;
  status(statusId, message);
  try {
    await operation();
  } catch (error) {
    status(statusId, error.message, "error");
  } finally {
    control.disabled = false;
  }
}

let previews = [];
let pageIndex = 0;

function showPage() {
  const page = previews[pageIndex];
  const image = byId("course-image");
  image.hidden = !page;
  byId("course-empty").hidden = Boolean(page);
  byId("course-nav").hidden = !page;
  if (!page) {
    image.removeAttribute("src");
    return;
  }
  image.src = page.image_url;
  image.alt = `课件第 ${page.page_number} 页`;
  byId("page-count").textContent = `第 ${page.page_number} / ${previews.length} 页`;
  byId("prev-page").disabled = pageIndex === 0;
  byId("next-page").disabled = pageIndex === previews.length - 1;
}

byId("course-image").addEventListener("error", () => {
  if (previews.length) status("course-status", "该页图片无法读取或已过期，请重新生成课件预览。", "error");
});

byId("prev-page").addEventListener("click", () => {
  pageIndex -= 1;
  showPage();
});
byId("next-page").addEventListener("click", () => {
  pageIndex += 1;
  showPage();
});

byId("course-form").addEventListener("submit", (event) => {
  event.preventDefault();
  const body = new FormData(event.currentTarget);
  previews = [];
  pageIndex = 0;
  showPage();
  run(event.currentTarget.querySelector('[type="submit"]'), "course-status", "正在转换课件并生成预览…", async () => {
    const preview = await request("documents/courseware", { method: "POST", body });
    previews = preview.pages;
    showPage();
    status("course-status", `已生成 ${previews.length} 页预览。`, "success");
  });
});

const resumeText = byId("resume-text");
const resumeFile = byId("resume-file");
const reparse = byId("resume-reparse");
const upload = byId("resume-form").querySelector('[type="submit"]');

function resetProfile() {
  byId("profile-details").hidden = true;
  byId("resume-profile").replaceChildren();
  byId("keywords").value = "";
  if (!byId("use-custom-questions").checked) resetQuestions();
}

function clearResume() {
  byId("resume-details").hidden = true;
  byId("resume-details").open = false;
  resumeText.value = "";
  byId("resume-pages").textContent = "";
  status("resume-status", "");
  resetProfile();
}

function showResume(resume) {
  resetProfile();
  const labels = {majors: "专业", roles: "岗位", duties: "职责与实践", achievements: "原文提及的成果或目标",
    skills: "专业技能", certificates: "证书与荣誉"};
  const profile = byId("resume-profile");
  for (const [key, label] of Object.entries(labels)) {
    const values = resume.profile?.[key];
    if (!values?.length) continue;
    const title = document.createElement("dt");
    const detail = document.createElement("dd");
    title.textContent = label;
    detail.textContent = values.join("；");
    profile.append(title, detail);
  }
  byId("profile-details").hidden = !profile.childElementCount;
  byId("keywords").value = resume.keywords.join("，");
  resumeText.value = resume.text;
  byId("resume-details").hidden = false;
  const modes = {text: "直接读取", ocr: "本地 OCR", blank: "未读到文字"};
  const pages = resume.pages || [];
  const low = pages.reduce((n, page) => n + page.low_confidence_blocks, 0);
  const notes = [];
  if (pages.length) {
    byId("resume-pages").textContent = pages.map(p =>
      `第 ${p.page} 页 · ${modes[p.method]}` + (p.low_confidence_blocks
        ? `（${p.low_confidence_blocks} 处待核对，含「${p.review_snippets.join("」「")}」）` : "")
    ).join("；");
    const scans = pages.filter(p => p.method === "ocr").length;
    notes.push(scans ? `本地 OCR 已识别 ${scans} 页，请核对原文。` : "已直接读取 PDF 文字。");
    if (low) notes.push(`${low} 个文字块置信度较低。`);
    if (pages.some(p => p.method === "blank")) notes.push("有页面未读到文字，请核对页码。");
  } else {
    notes.push("已按校对后的文字更新。");
    byId("resume-pages").textContent = "当前使用手动校对的文字。";
  }
  notes.push(resume.keywords.length ? `已提取 ${resume.keywords.length} 个关键词。` : "可在下方手动填写关键词。");
  status("resume-status", notes.join(""), "success");
}

function parseResume(message, operation) {
  run(upload, "resume-status", message, async () => {
    resumeFile.disabled = reparse.disabled = resumeText.readOnly = true;
    try {
      showResume(await operation());
    } finally {
      resumeFile.disabled = reparse.disabled = resumeText.readOnly = false;
    }
  });
}

resumeFile.addEventListener("change", clearResume);
byId("resume-form").addEventListener("submit", (event) => {
  event.preventDefault();
  const body = new FormData(event.currentTarget);
  clearResume();
  parseResume("正在本机解析简历，扫描页将逐页识别…", () => request("documents/resume", { method: "POST", body }));
});
resumeText.addEventListener("input", () => {
  resetProfile();
  status("resume-status", "文字已修改，请点击下方按钮重新提取要点。");
});
reparse.addEventListener("click", () => {
  parseResume("正在更新要点…", () => request("documents/resume/text", jsonOptions("POST", { text: resumeText.value })));
});

let questionRevision = 0;
function resetQuestions() {
  questionRevision += 1;
  byId("review-custom-link").hidden = true;
  byId("question-list").hidden = true;
  status("question-status", "");
}
byId("question-form").addEventListener("input", resetQuestions);
byId("question-form").addEventListener("submit", (event) => {
  event.preventDefault();
  const revision = ++questionRevision;
  const keywords = byId("keywords").value.split(/[,，、;；\n]/).map((word) => word.trim()).filter(Boolean);
  const category = byId("category").value;
  const items = byId("question-list");
  const manual = byId("use-custom-questions").checked;
  const custom_questions = byId("custom-question-input").value.split(/\r?\n/).map((line) => line.trim()).filter(Boolean);
  const reviewLink = byId("review-custom-link");
  reviewLink.hidden = true;
  items.replaceChildren();
  items.hidden = true;
  run(event.currentTarget.querySelector('[type="submit"]'), "question-status", "正在生成本地题单…", async () => {
    if (manual && !custom_questions.length) throw new Error("请至少输入一道面试题。");
    const questions = await request("practice/questions", jsonOptions("POST", {
      category, keywords: manual ? [] : keywords, custom_questions: manual ? custom_questions : [],
    }));
    if (revision !== questionRevision) return;
    for (const question of questions) {
      const item = document.createElement("li");
      item.textContent = question.prompt;
      items.append(item);
    }
    items.hidden = false;
    if (category !== "defense") {
      try {
        sessionStorage.setItem("stagelens.custom-question-set", JSON.stringify({
          category, keywords: manual ? [] : keywords, questions: questions.map((item) => item.prompt),
        }));
      } catch {
        status("question-status", "题单已校验。浏览器未允许会话存储，请复制题单到复盘页。");
        return;
      }
      reviewLink.hidden = false;
    }
    const count = questions.filter((item) => item.id.includes("-resume-")).length;
    status("question-status", manual ? `已校验 ${questions.length} 道题。` :
      `已生成 ${questions.length} 道题，其中 ${count} 道为关键词追问。`, "success");
  });
});

byId("use-custom-questions").addEventListener("change", (event) => {
  const active = event.target.checked;
  byId("custom-question-fields").hidden = !active;
  byId("keywords").disabled = active;
  byId("category").querySelector('option[value="defense"]').disabled = active;
  if (active && byId("category").value === "defense") byId("category").value = "technical";
  if (!active) byId("review-custom-link").hidden = true;
});

mountAISettings(byId("week1-ai-settings")).load();
