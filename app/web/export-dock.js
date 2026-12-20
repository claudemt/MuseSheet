export const LIVE_STATUSES = new Set(["queued", "running"]);
export const TERMINAL_STATUSES = new Set(["succeeded", "failed", "cancelled", "stale"]);
const FORMAT_LABELS = {pdf: "PDF", midi: "MIDI", mp3: "MP3", mp4: "MP4"};

export function formatEta(seconds) {
  const total = Math.max(0, Math.round(Number(seconds) || 0));
  if (!total) return "";
  const minutes = Math.floor(total / 60);
  const rest = total % 60;
  if (minutes >= 60) {
    const hours = Math.floor(minutes / 60);
    return `${hours} 小时 ${minutes % 60} 分`;
  }
  if (minutes > 0) return `${minutes} 分 ${rest} 秒`;
  return `${rest} 秒`;
}

export function progressPercent(job) {
  if (job?.status === "succeeded") return 100;
  const value = Number(job?.progress?.percent);
  if (!Number.isFinite(value)) return 0;
  return Math.max(0, Math.min(100, Math.round(value)));
}

export function jobFormats(kind) {
  return String(kind || "").split("+").filter(Boolean)
    .map((format) => FORMAT_LABELS[format] || format.toUpperCase()).join(" · ");
}

export function taskName(job) {
  const song = job?.song || "导出任务";
  const formats = jobFormats(job?.kind);
  return formats ? `${song} · ${formats}` : song;
}

export function normalizeStatus(status) {
  if (status === "succeeded") return "done";
  if (status === "failed") return "error";
  return status || "";
}

export function handleTextFor(status) {
  if (status === "succeeded" || status === "done") return "已完成";
  if (status === "failed" || status === "error") return "导出失败";
  if (status === "cancelled") return "已取消";
  if (status === "stale") return "源谱已更新";
  return "导出中";
}

export function activeDetail(job, progressOverride = null) {
  const progress = progressOverride || job?.progress || {};
  const raw = String(progress.message || job?.message || "正在导出…");
  const stage = raw.replace(/^正在/, "").replace(/[…\.]{1,3}$/, "").trim();
  const completed = Number(progress.completed);
  const total = Number(progress.total);
  let counts = "";
  if (Number.isFinite(completed) && Number.isFinite(total) && total > 0) {
    const pair = `${completed}/${total}`;
    if (!stage.includes(pair)) {
      const unit = progress.unit || (progress.stage === "video" ? "秒" : "");
      counts = unit === "秒" ? `${completed}/${total} 秒` : (unit ? `${completed}/${total} ${unit}` : pair);
    }
  }
  const eta = formatEta(progress.etaSeconds);
  return [stage || "正在导出", counts, eta ? `剩 ${eta}` : ""].filter(Boolean).join(" · ");
}

export function terminalDetail(job) {
  const status = job?.status;
  const message = String(job?.message || "").trim();
  if (status === "failed") return `导出失败：${message || "稍后重试"}`;
  if (status === "stale") return message || "源谱或播放配置已更新，重新导出";
  if (status === "cancelled") return message || "已取消";
  return "导出完成，产品已更新。";
}

export function buildExportDockView(jobs = [], {open = false, retrying = false, cancellingId = null} = {}) {
  const all = Array.isArray(jobs) ? jobs : [];
  const running = all.filter((job) => job?.status === "running");
  const queued = all.filter((job) => job?.status === "queued")
    .sort((left, right) => String(left.created || "").localeCompare(String(right.created || "")));
  const activeJobs = [...running, ...queued];
  if (activeJobs.length) {
    const cards = running.map((job) => ({
      id: job.id,
      name: taskName(job),
      status: "running",
      active: true,
      cancelable: Boolean(job.cancelable) && cancellingId !== job.id,
      cancelling: cancellingId === job.id,
      percent: progressPercent(job),
      detail: retrying ? "暂时无法确认导出进度，正在重新连接…" : activeDetail(job),
    }));
    queued.forEach((job, index) => {
      const ahead = running.length + index;
      cards.push({
        id: job.id,
        name: taskName(job),
        status: "queued",
        active: true,
        cancelable: Boolean(job.cancelable) && cancellingId !== job.id,
        cancelling: cancellingId === job.id,
        percent: 0,
        detail: retrying
          ? "暂时无法确认导出进度，正在重新连接…"
          : (ahead > 0 ? `排队中，前面还有 ${ahead} 个` : "排队中，即将开始"),
      });
    });
    return {
      visible: true,
      open: Boolean(open),
      active: true,
      terminalStatus: "",
      handleText: retrying ? "连接中断，正在重试" : "导出中",
      cards,
    };
  }
  const terminal = all.find((job) => TERMINAL_STATUSES.has(job?.status));
  if (!terminal) {
    return {visible: false, open: false, active: false, terminalStatus: "", handleText: "", cards: []};
  }
  return {
    visible: true,
    open: Boolean(open),
    active: false,
    terminalStatus: normalizeStatus(terminal.status),
    handleText: handleTextFor(terminal.status),
    cards: [{
      id: terminal.id,
      name: taskName(terminal),
      status: normalizeStatus(terminal.status),
      active: false,
      cancelable: false,
      cancelling: false,
      percent: progressPercent(terminal),
      detail: terminalDetail(terminal),
    }],
  };
}

function cardElement(card, doc) {
  const element = doc.createElement("div");
  element.className = `export-dock-task ${card.status || (card.active ? "running" : "done")}`;
  element.dataset.exportTask = card.id || "";
  const head = doc.createElement("div");
  head.className = "export-dock-task-head";
  const name = doc.createElement("span");
  name.className = "export-dock-task-name";
  name.textContent = card.name || "导出任务";
  name.title = card.name || "导出任务";
  head.append(name);
  if (card.active && (card.cancelable || card.cancelling)) {
    const button = doc.createElement("button");
    button.type = "button";
    button.className = "export-dock-cancel";
    button.dataset.exportCancel = card.id || "";
    button.disabled = Boolean(card.cancelling) || !card.cancelable;
    button.textContent = card.cancelling ? "取消中…" : "取消";
    head.append(button);
  }
  const progress = doc.createElement("div");
  progress.className = "export-dock-progress";
  const bar = doc.createElement("span");
  bar.style.width = `${card.percent}%`;
  progress.append(bar);
  const detail = doc.createElement("div");
  detail.className = "export-dock-detail";
  detail.textContent = card.detail || "";
  detail.title = card.detail || "";
  element.append(head, progress, detail);
  return element;
}

export function createExportDock({root, onCancel = null, documentRef = document} = {}) {
  const handle = root?.querySelector?.("[data-export-handle]") || root?.querySelector?.(".export-dock-handle");
  const tasks = root?.querySelector?.("[data-export-tasks]") || root?.querySelector?.(".export-dock-tasks");
  let jobs = [];
  let open = false;
  let retrying = false;
  let cancellingId = null;
  let dismissed = new Set();
  let observedActive = false;
  let view = buildExportDockView([]);

  function render() {
    const visibleJobs = jobs.filter((job) => {
      if (!TERMINAL_STATUSES.has(job?.status)) return true;
      return observedActive && !dismissed.has(job.id);
    });
    view = buildExportDockView(visibleJobs, {open, retrying, cancellingId});
    if (root) {
      root.hidden = !view.visible;
      root.classList.toggle("open", view.open);
      root.classList.toggle("active", view.active);
      root.classList.toggle("done", view.terminalStatus === "done");
      root.classList.toggle("error", view.terminalStatus === "error");
      root.classList.toggle("cancelled", view.terminalStatus === "cancelled");
      root.classList.toggle("stale", view.terminalStatus === "stale");
      root.classList.toggle("no-cancel", view.active && !view.cards.some((card) => card.cancelable || card.cancelling));
    }
    if (handle) {
      handle.textContent = view.handleText || "导出中";
      handle.setAttribute("aria-expanded", String(view.open));
    }
    if (tasks) tasks.replaceChildren(...view.cards.map((card) => cardElement(card, documentRef)));
  }

  function update(nextJobs, options = {}) {
    jobs = Array.isArray(nextJobs) ? nextJobs : [];
    if (jobs.some((job) => LIVE_STATUSES.has(job?.status))) observedActive = true;
    if (options.retrying != null) retrying = Boolean(options.retrying);
    if (cancellingId) {
      const job = jobs.find((item) => item.id === cancellingId);
      if (!job || !LIVE_STATUSES.has(job.status)) cancellingId = null;
    }
    if (options.open != null) open = Boolean(options.open);
    render();
    return view;
  }

  function setOpen(next) {
    open = Boolean(next);
    render();
  }

  function setRetrying(next) {
    retrying = Boolean(next);
    render();
  }

  function dismiss() {
    const terminal = jobs.find((job) => TERMINAL_STATUSES.has(job?.status));
    if (terminal) dismissed.add(terminal.id);
    open = false;
    render();
  }

  function handleClick() {
    if (view.active) setOpen(!open);
    else dismiss();
  }

  function cancelCard(id) {
    if (!id || !onCancel) return;
    cancellingId = id;
    render();
    Promise.resolve(onCancel(id)).catch(() => {
      if (cancellingId === id) cancellingId = null;
      render();
    });
  }

  function bind() {
    handle?.addEventListener("click", handleClick);
    tasks?.addEventListener("click", (event) => {
      const button = event.target?.closest?.("[data-export-cancel]");
      if (!button || button.disabled) return;
      cancelCard(button.getAttribute("data-export-cancel"));
    });
  }

  render();
  return {
    bind,
    update,
    setOpen,
    setRetrying,
    dismiss,
    getView: () => view,
  };
}
