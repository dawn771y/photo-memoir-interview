"use strict";

const get = (id) => document.getElementById(id);
const token = document.querySelector('meta[name="interview-token"]').content;
const gates = {
  ready: "可以继续",
  slow: "先放缓",
  paused: "已暂停",
  ended: "已结束",
};
const permissions = {
  draft: "本地待确认",
  private: "仅本地保留",
  approved: "老人确认允许入书",
};
let project = null;
let snapshot = null;
let photoId = "";
let pending = false;

function escapeHtml(value) {
  return String(value).replace(/[&<>"']/g, (char) => ({
    "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;",
  })[char]);
}

function status(message) {
  get("feedback").textContent = message;
}

async function request(path, method = "GET", data) {
  const result = await fetch(path, {
    method,
    headers: { "X-Interview-Token": token, "Content-Type": "application/json" },
    body: data === undefined ? undefined : JSON.stringify(data),
  });
  const value = await result.json();
  if (!result.ok) throw new Error(value.error);
  return value;
}

function formValues(form) {
  return Object.fromEntries(new FormData(form));
}

function currentPhoto() {
  return snapshot.photos.find((photo) => String(photo.id) === photoId);
}

function invalidatePrompt() {
  get("prompt-label").hidden = true;
  get("prompt").value = "";
}

function renderCard() {
  const { state, light_rounds: rounds } = snapshot.interview;
  const photo = currentPhoto();
  get("state-label").textContent = gates[state];
  get("state-label").dataset.state = state;
  get("ai-panel").hidden = state !== "ready" || !photo;
  get("resume").hidden = !(state === "slow" || (state === "paused" && rounds >= 2));
  get("new-turn").hidden = state === "ended";
  get("gate-actions").hidden = state === "ended";
  get("pause-now").hidden = state === "paused";
  for (const option of get("new-turn").elements.signal.options) {
    option.disabled = option.value === "light" && state !== "paused";
  }
  if (state === "ended") {
    get("card").innerHTML = "<p>这次就先聊到这里。可以回看和整理素材。</p>";
  } else if (state === "paused") {
    get("card").innerHTML = '<p class="spoken">「好，咱们先停一下。今天聊到哪儿，您说了算。」</p>'
      + `<p>暂停后的轻松交流已记录 ${rounds} 轮。老人想结束时，选择「想结束这场访谈」。</p>`;
  } else if (state === "slow") {
    get("card").innerHTML = '<p class="spoken">「咱们慢慢来，这段可以先放一放。」</p>';
  } else if (photo) {
    const anchor = escapeHtml(photo.anchor);
    get("card").innerHTML = `<p><strong>线索</strong> ${anchor}</p>
      <p class="spoken">「看到这个细节，您最先想起哪件小事？」</p>
      <p><strong>备选</strong>「这个细节，您以前在哪儿见过？」</p>
      <p class="hint">老人愿意聊时，两句选一句。问完先听回答，再记下这一轮的状态。</p>`;
  } else {
    get("card").innerHTML = "<p>先添加一个老人愿意聊的照片细节或旧物。</p>";
  }
}

function renderPhoto() {
  const photo = currentPhoto();
  get("share-anchor").checked = false;
  const photoUrl = photo ? `/api/interviews/${project}/photos/${photo.id}` : "";
  get("photo-preview").innerHTML = photo ? `
    ${photo.mime ? `<img src="${photoUrl}" alt="访谈照片">` : ""}
    <button type="button" class="quiet" data-delete="${photoUrl}">移除这一条线索</button>` : "";
  invalidatePrompt();
  renderCard();
}

function renderTurns() {
  const { turns } = snapshot;
  get("turns").innerHTML = turns.length ? turns.map((turn) => {
    const options = Object.entries(permissions).map(([key, label]) =>
      `<option value="${key}" ${key === turn.use_state ? "selected" : ""}>${label}</option>`
    ).join("");
    const url = `/api/interviews/${project}/turns/${turn.id}`;
    return `<article class="turn">
      <p class="turn-title">口述 ${turn.id}${turn.event_year ? ` · ${escapeHtml(turn.event_year)}` : ""}</p>
      <blockquote>${escapeHtml(turn.words)}</blockquote>
      <form data-review="${url}">
        <details class="turn-editor">
          <summary>编辑原话和时间</summary>
          <label>老人原话<textarea name="words" required maxlength="8000" rows="4" disabled>${escapeHtml(turn.words)}</textarea></label>
          <label>事件时间<input name="year" value="${escapeHtml(turn.event_year)}" maxlength="48" disabled></label>
        </details>
        <label>使用范围<select name="use_state">${options}</select></label>
        <label class="check"><input name="share_ai" type="checkbox" ${turn.share_ai ? "checked" : ""}>老人同意将这条原话发给外部 AI。</label>
        <div class="actions">
          <button class="secondary" type="submit">保存修改</button>
          <button class="quiet" type="button" data-delete="${url}">删除口述</button>
        </div>
      </form>
    </article>`;
  }).join("") : "<p>还没有保存的原话。</p>";
  get("ai-turns").innerHTML = '<option value="">只用照片或旧物的线索</option>'
    + turns.filter((turn) => turn.share_ai && turn.use_state !== "private")
      .map((turn) => `<option value="${turn.id}">口述 ${turn.id}</option>`).join("");
  const download = get("download");
  download.hidden = !turns.some((turn) => turn.use_state === "approved");
  download.href = `/api/interviews/${project}/memoir`;
}

async function loadProject() {
  if (project === null) {
    get("workspace").hidden = true;
    return;
  }
  snapshot = await request(`/api/interviews/${project}`);
  get("workspace").hidden = false;
  const { photos } = snapshot;
  if (!currentPhoto()) photoId = photos.length ? String(photos[0].id) : "";
  get("photos").innerHTML = photos.length ? photos.map((photo) =>
    `<option value="${photo.id}">${escapeHtml(photo.anchor)}</option>`
  ).join("") : '<option value="">暂无线索</option>';
  get("photos").value = photoId;
  renderPhoto();
  renderTurns();
}

async function loadList(selected = project) {
  const rows = await request("/api/interviews");
  project = selected ?? rows[0]?.id ?? null;
  get("interviews").innerHTML = rows.length ? rows.map((row) =>
    `<option value="${row.id}">${escapeHtml(row.title)}</option>`
  ).join("") : '<option value="">请先新建访谈</option>';
  get("interviews").value = project === null ? "" : String(project);
  await loadProject();
}

function syncTurnForm() {
  const show = get("use-state").value !== "skip";
  get("turn-fields").hidden = !show;
  for (const input of get("turn-fields").querySelectorAll("input, textarea")) {
    input.disabled = !show;
  }
  get("new-turn").elements.words.required = show;
}

function encodeImage(file) {
  if (file.size > 8 * 1024 * 1024) throw new Error("图片超过 8 MB。");
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.addEventListener("load", () => resolve(reader.result.split(",", 2)[1]));
    reader.addEventListener("error", () => reject(new Error("无法读取照片文件。")));
    reader.readAsDataURL(file);
  });
}

function onForm(id, operation) {
  get(id).addEventListener("submit", (event) => {
    event.preventDefault();
    void action(() => operation(event.currentTarget));
  });
}

async function action(operation) {
  if (pending) return;
  pending = true;
  status("");
  try {
    await operation();
  } catch (error) {
    status(error.message || "操作失败，请重试。");
  } finally {
    pending = false;
  }
}

onForm("new-interview", async (form) => {
  const result = await request("/api/interviews", "POST", formValues(form));
  form.reset();
  await loadList(result.id);
  status("已新建访谈。");
});

onForm("new-photo", async (form) => {
  const image = form.elements.file.files[0];
  const data = { anchor: form.elements.anchor.value };
  if (image) data.image = await encodeImage(image);
  await request(`/api/interviews/${project}/photos`, "POST", data);
  form.reset();
  photoId = "";
  await loadProject();
  status("已保存线索。");
});

onForm("new-turn", async (form) => {
  await request(`/api/interviews/${project}/turns`, "POST", formValues(form));
  form.reset();
  syncTurnForm();
  await loadProject();
  status("已记录这一轮。");
});

onForm("resume", async (form) => {
  await request(`/api/interviews/${project}/resume`, "POST", formValues(form));
  form.reset();
  await loadProject();
  status("已恢复采访。请选老人同意的话题。");
});

get("interviews").addEventListener("change", (event) => {
  const next = Number(event.target.value);
  if (pending) {
    event.target.value = project === null ? "" : String(project);
    return;
  }
  void action(async () => {
    if (get("new-turn").elements.words.value.trim()
        && !window.confirm("切换访谈会清空尚未保存的原话。继续切换？")) {
      event.target.value = String(project);
      return;
    }
    for (const id of ["new-photo", "new-turn", "resume"]) get(id).reset();
    syncTurnForm();
    project = next;
    photoId = "";
    await loadProject();
  });
});

get("photos").addEventListener("change", (event) => {
  photoId = event.target.value;
  renderPhoto();
});
get("ai-turns").addEventListener("change", invalidatePrompt);
get("use-state").addEventListener("change", syncTurnForm);

for (const [id, signal, message] of [
  ["pause-now", "pause", "已暂停访谈。"],
  ["end-now", "end", "已结束访谈。"],
]) {
  get(id).addEventListener("click", () => {
    if (signal === "end" && !window.confirm("结束这场访谈？尚未保存的编辑会清空，已保存的口述可继续整理。")) return;
    void action(async () => {
      await request(`/api/interviews/${project}/turns`, "POST", { signal, use_state: "skip" });
      if (signal === "end") {
        get("new-turn").reset();
        syncTurnForm();
      }
      await loadProject();
      status(message);
    });
  });
}


get("share-anchor").addEventListener("change", invalidatePrompt);
get("copy-prompt").addEventListener("click", () => {
  void action(async () => {
    invalidatePrompt();
    const result = await request(`/api/interviews/${project}/prompt`, "POST", {
      photo_id: Number(photoId),
      turn_id: Number(get("ai-turns").value) || null,
      share_anchor: get("share-anchor").checked,
    });
    get("prompt").value = result.prompt;
    get("prompt-label").hidden = false;
    get("prompt").focus();
    get("prompt").select();
  });
});

// Keep unopened editors out of permission-only submissions.
document.addEventListener("toggle", (event) => {
  const editor = event.target;
  if (!editor.classList.contains("turn-editor")) return;
  for (const input of editor.querySelectorAll("input, textarea")) {
    input.disabled = !editor.open;
  }
}, true);

document.addEventListener("submit", (event) => {
  const form = event.target;
  const route = form.dataset.review;
  if (!route) return;
  event.preventDefault();
  void action(async () => {
    await request(route, "POST", formValues(form));
    await loadProject();
    status("已保存口述修改。");
  });
});

document.addEventListener("click", (event) => {
  const button = event.target.closest("button[data-delete]");
  if (!button || pending) return;
  if (!window.confirm("从本地访谈中删除这一条记录？")) return;
  void action(async () => {
    await request(button.dataset.delete, "DELETE");
    await loadProject();
    status("已删除。");
  });
});

syncTurnForm();
void action(() => loadList());
