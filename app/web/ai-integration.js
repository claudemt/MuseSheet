import {api} from "./api.js";

export function contextSummaryText({selectedCount = 0, passage = null, measureRange = ""} = {}) {
  if (passage) {
    const range = passage.label || (Number.isInteger(passage.start) && Number.isInteger(passage.end)
      ? (passage.start === passage.end
        ? `第 ${passage.start + 1} 小节`
        : `第 ${passage.start + 1}–${passage.end + 1} 小节`)
      : "");
    const staves = Array.isArray(passage.staves) ? passage.staves.length : Number(passage.staves) || 0;
    return [range, staves ? `${staves} 个谱表` : ""].filter(Boolean).join(" · ") || "已选小节";
  }
  if (selectedCount > 0) {
    return [`已选 ${selectedCount} 个音符`, measureRange].filter(Boolean).join(" · ");
  }
  return "全谱";
}

export function mountAssistant(host = {}) {
  const container = document.getElementById("ai-panel");
  const badge = document.getElementById("ai-badge");
  const isPanelOpen = () => Boolean(host.isPanelOpen?.());
  let controller = null;

  if (!container || !window.ShareAgent || typeof window.ShareAgent.mount !== "function") {
    if (container) container.textContent = "组件加载失败";
    return {
      isLoaded: false,
      onOpen() {},
      onClose() {},
      onProjectChanged() {},
      refreshContext() {},
      refreshSessions() { return Promise.resolve(); },
      focus() {},
      destroy() {},
    };
  }

  function getStatus() {
    try {
      const raw = typeof controller?.getStatus === "function" ? controller.getStatus() : null;
      if (!raw || typeof raw !== "object") return {};
      return {...raw};
    } catch (_error) {
      return {};
    }
  }

  function getPendingCount() {
    try {
      const count = typeof controller?.getPendingCount === "function" ? controller.getPendingCount() : null;
      if (count !== null && count !== undefined && Number.isFinite(Number(count))) {
        return Math.max(0, Number(count));
      }
    } catch (_error) {

    }
    return Math.max(0, Number(getStatus().pendingCount) || 0);
  }

  function clearPreview(changeId, options) {
    if (typeof host.clearPreview === "function") host.clearPreview(changeId, options);
  }

  function syncBadge() {
    if (!badge) return;
    if (isPanelOpen()) {
      badge.hidden = true;
      badge.textContent = "";
      return;
    }
    const pending = getPendingCount();
    const status = getStatus();
    if (pending > 0) {
      badge.hidden = false;
      badge.textContent = pending > 99 ? "99+" : String(pending);
    } else if (status.running || status.streaming) {
      badge.hidden = false;
      badge.textContent = "•";
    } else {
      badge.hidden = true;
      badge.textContent = "";
    }
  }

  async function refreshHost() {
    try {
      await host.refresh?.();
    } catch (_error) {

    }
  }

  async function previewChange(change) {
    if (!change || !change.id) throw new Error("无效修改");
    const win = host.getWindow?.() || {start: 0, count: 64};
    const params = new URLSearchParams({
      start: String(Number.isInteger(win.start) ? win.start : 0),
      count: String(Number.isInteger(win.count) ? win.count : 64),
    });
    const data = await api(`/api/ai/changes/${encodeURIComponent(change.id)}/preview?${params}`);
    const preview = data.preview || {};
    const payload = change.payload || {};
    const summary = Array.isArray(preview.summary) ? preview.summary
      : (Array.isArray(payload.summary) ? payload.summary : [change.summary || change.title || ""]);
    host.applyPreview?.({
      runId: change.id,
      changeId: change.id,
      fingerprint: preview.fingerprint || payload.fingerprint || "",
      count: preview.count ?? payload.count ?? 0,
      types: preview.types || payload.types || [],
      summary,
      base_version: preview.base_version ?? payload.base_version ?? null,
      base_revision: preview.base_revision ?? payload.base_revision ?? null,
    });
    syncBadge();
    return preview;
  }

  const hooks = {
    async getContext() {
      const info = await host.getContext?.();
      const session = host.getSession?.();
      const source = info && typeof info === "object" ? info : {};
      const payload = {...(source.payload && typeof source.payload === "object" ? source.payload : source)};
      if (session) {
        payload.song = session.song || payload.song || "";
        payload.session = session.session || payload.session || "";
        payload.revision = session.revision || payload.revision || "";
        payload.version = session.version ?? payload.version ?? null;
      }
      if (source.label) payload.label = source.label;
      return payload;
    },
    async onProposed(change) {
      if (!change || !change.id || change.kind !== "score_commands") return;
      if (change.status && change.status !== "proposed" && change.status !== "failed") return;
      try {
        await previewChange(change);
      } catch (_error) {

      }
    },
    async onPreview(change) {
      return previewChange(change);
    },
    async onApplied(change, result) {
      clearPreview(change?.id, {render: false, controls: false});
      if (result && result.session && result.index && typeof host.applySession === "function") {
        host.applySession(result);
      } else {
        await refreshHost();
      }
      syncBadge();
    },
    async onApplyError(change, error) {
      try {
        const data = error && typeof error === "object" ? error.data : null;
        host.applyError?.(change, {
          code: error?.code || data?.code || "",
          message: error?.message || data?.message || data?.error || String(error || "应用失败"),
          status: error?.status ?? data?.status ?? null,
          data,
          cause: error,
        });
      } catch (_ignored) {

      }
      syncBadge();
    },
    async onDiscarded(change) {
      clearPreview(change?.id);
      syncBadge();
    },
    async onUndo() {
      clearPreview();
      await refreshHost();
      syncBadge();
    },
    async onSessionLoaded() {
      clearPreview();
      await refreshHost();
      syncBadge();
    },
    async onNewSession() {
      clearPreview();
      await refreshHost();
      syncBadge();
    },
    async onRunFinished() {
      await refreshHost();
      syncBadge();
    },
    async onWorkflowStarted() {
      syncBadge();
    },
    async onWorkflowFinished() {
      await refreshHost();
      syncBadge();
    },
  };

  controller = window.ShareAgent.mount(container, {
    title: "AI助手",
    apiBase: "/api/ai",
    hooks,
  });

  function focusInput() {
    try {
      controller?.focusInput?.();
    } catch (_error) {

    }
  }

  return {
    controller,
    get isLoaded() { return Boolean(getStatus().connected); },
    onOpen() {
      if (badge) badge.hidden = true;
      if (controller && getStatus().connected === false) {
        Promise.resolve(controller.refresh?.()).catch(() => {});
      }
      focusInput();
    },
    onClose() {
      const active = document.activeElement;
      if (active && container.contains(active) && typeof active.blur === "function") active.blur();
      syncBadge();
      if (badge && badge.hidden) {
        badge.hidden = false;
        badge.textContent = "•";
      }
    },
    onProjectChanged() {
      clearPreview();
      Promise.resolve(controller?.refresh?.()).catch(() => {});
    },
    refreshContext() {
      syncBadge();
    },
    refreshSessions() {
      return Promise.resolve(controller?.refresh?.()).catch(() => {});
    },
    focus: focusInput,
    destroy() {
      if (controller?.destroy) controller.destroy();
    },
  };
}
