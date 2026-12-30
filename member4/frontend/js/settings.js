export async function fetchJSON(path, options) {
  let response;
  try {
    response = await fetch(path, options);
  } catch {
    throw new Error("无法连接 StageLens，请确认本地服务正在运行。");
  }
  const body = await response.json().catch(() => null);
  if (!response.ok) {
    if (response.status >= 500) throw new Error(`服务暂时无法处理请求（HTTP ${response.status}），请稍后重试。`);
    const issue = Array.isArray(body?.detail) ? body.detail[0] : null;
    const detail = typeof body?.detail === "string" ? body.detail : issue?.msg;
    throw new Error(detail ?? `请求失败（HTTP ${response.status}）。`);
  }
  if (body === null) throw new Error("服务返回的内容无法读取，请刷新页面后重试。");
  return body;
}

export const jsonRequest = (method, payload) => ({
  method, headers: { "Content-Type": "application/json" }, body: JSON.stringify(payload),
});

export function mountAISettings(container) {
  container.innerHTML = `<form>
    <fieldset class="stack" disabled>
      <label class="checkbox"><input name="enabled" type="checkbox"> 启用外部 AI 增强</label>
      <label class="stack">Base URL <input name="base_url" type="url" required placeholder="https://api.openai.com/v1"></label>
      <label class="stack">Model <input name="model" spellcheck="false"></label>
      <label class="stack"><span>API Key <span data-key-state class="hint"></span></span>
        <input name="api_key" type="password" autocomplete="new-password">
      </label>
      <label class="checkbox" data-clear-row hidden><input name="clear_key" type="checkbox"> 清除已保存的密钥</label>
      <div class="row buttons">
        <button type="submit">保存设置</button>
        <button type="button" class="secondary" data-test-connection>测试已保存配置</button>
      </div>
    </fieldset>
    <p data-settings-status class="status" role="status"></p>
  </form>`;
  const endpoint = "/review/api/settings/ai";
  const form = container.querySelector("form");
  const fields = form.querySelector("fieldset");
  const status = form.querySelector("[data-settings-status]");
  const field = (name) => form.elements.namedItem(name);
  const keyField = field("api_key");
  const clearField = field("clear_key");

  function show(settings) {
    field("enabled").checked = settings.enabled;
    field("base_url").value = settings.base_url;
    field("model").value = settings.model;
    form.querySelector("[data-key-state]").textContent = settings.has_api_key ? "已保存 · 留空时沿用原地址的密钥" : "尚未保存";
    form.querySelector("[data-clear-row]").hidden = !settings.has_api_key;
    clearField.checked = false;
    keyField.value = "";
    keyField.disabled = false;
  }

  async function run(task, initial) {
    fields.disabled = true;
    status.textContent = initial;
    status.className = "status";
    try {
      await task();
    } catch (error) {
      status.textContent = error.message;
      status.className = "status error";
    } finally {
      fields.disabled = false;
    }
  }

  clearField.addEventListener("change", () => {
    keyField.disabled = clearField.checked;
    if (clearField.checked) keyField.value = "";
  });
  form.addEventListener("submit", (event) => {
    event.preventDefault();
    const settings = {
      enabled: field("enabled").checked,
      base_url: field("base_url").value,
      model: field("model").value,
    };
    if (clearField.checked) settings.api_key = null;
    else if (keyField.value.trim()) settings.api_key = keyField.value.trim();
    run(async () => {
      show(await fetchJSON(endpoint, jsonRequest("PUT", settings)));
      status.textContent = "设置已保存。";
      status.className = "status success";
    }, "正在保存设置…");
  });
  form.querySelector("[data-test-connection]").addEventListener("click", () => run(async () => {
    const result = await fetchJSON(`${endpoint}/test`, { method: "POST" });
    status.textContent = result.message;
    status.className = result.ok ? "status success" : "status error";
  }, "正在测试已保存的配置…"));

  return {
    load: () => run(async () => {
      show(await fetchJSON(endpoint));
      status.textContent = "";
    }, "正在读取设置…"),
    clearKey: () => { keyField.value = ""; },
  };
}
