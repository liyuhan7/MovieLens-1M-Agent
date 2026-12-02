const STORAGE_KEY = "movielens_studio_sessions_v1";
const MAX_SESSIONS = 40;

function makeId() {
  return "s_" + Date.now().toString(36) + "_" + Math.random().toString(36).slice(2, 7);
}

export function createEmptySession(title = "新分析会话") {
  const now = Date.now();
  return {
    id: makeId(),
    title,
    createdAt: now,
    updatedAt: now,
    activeRunId: null,
    followupRunId: null,
    contextEntities: {},
    messages: [], // { id, role: "user"|"agent"|"error", text, title?, status?, runId?, mode?, elapsed? }
  };
}

export class SessionStore {
  constructor() {
    this.sessions = [];
    this.activeId = null;
    this.load();
  }

  load() {
    try {
      const raw = localStorage.getItem(STORAGE_KEY);
      if (raw) {
        const parsed = JSON.parse(raw);
        if (Array.isArray(parsed.sessions) && parsed.sessions.length) {
          this.sessions = parsed.sessions;
          this.activeId = parsed.activeId && this.sessions.some((s) => s.id === parsed.activeId)
            ? parsed.activeId
            : this.sessions[0].id;
          return;
        }
      }
    } catch {
      // Fall back to fresh default session
    }
    const fresh = createEmptySession();
    this.sessions = [fresh];
    this.activeId = fresh.id;
    this.save();
  }

  save() {
    try {
      const trimmed = this.sessions.slice(0, MAX_SESSIONS);
      localStorage.setItem(STORAGE_KEY, JSON.stringify({
        activeId: this.activeId,
        sessions: trimmed,
      }));
    } catch {
      // Ignore quota issues in private browsing
    }
  }

  active() {
    return this.sessions.find((s) => s.id === this.activeId) || this.sessions[0];
  }

  list(query = "") {
    const q = query.trim().toLowerCase();
    const sorted = [...this.sessions].sort((a, b) => (b.updatedAt || 0) - (a.updatedAt || 0));
    if (!q) return sorted;
    return sorted.filter((s) =>
      s.title.toLowerCase().includes(q) ||
      s.messages.some((m) => (m.text || "").toLowerCase().includes(q))
    );
  }

  create(title = "新分析会话") {
    const sess = createEmptySession(title);
    this.sessions.unshift(sess);
    this.activeId = sess.id;
    this.save();
    return sess;
  }

  select(id) {
    if (this.sessions.some((s) => s.id === id)) {
      this.activeId = id;
      this.save();
    }
    return this.active();
  }

  rename(id, title) {
    const sess = this.sessions.find((s) => s.id === id);
    const cleaned = (title || "").trim();
    if (sess && cleaned) {
      sess.title = cleaned.slice(0, 48);
      sess.updatedAt = Date.now();
      this.save();
    }
  }

  remove(id) {
    this.sessions = this.sessions.filter((s) => s.id !== id);
    if (!this.sessions.length) {
      const fresh = createEmptySession();
      this.sessions = [fresh];
      this.activeId = fresh.id;
    } else if (this.activeId === id) {
      this.activeId = this.sessions[0].id;
    }
    this.save();
    return this.active();
  }

  clearActive() {
    const sess = this.active();
    sess.messages = [];
    sess.activeRunId = null;
    sess.followupRunId = null;
    sess.contextEntities = {};
    sess.title = "新分析会话";
    sess.updatedAt = Date.now();
    this.save();
    return sess;
  }

  appendMessage(msg) {
    const sess = this.active();
    sess.messages.push({ id: makeId(), ...msg });
    if (sess.title === "新分析会话" && msg.role === "user" && msg.text) {
      sess.title = msg.text.replace(/\s+/g, " ").trim().slice(0, 26);
    }
    sess.updatedAt = Date.now();
    this.save();
    return sess;
  }

  setActiveRun(runId, contextEntities = null) {
    const sess = this.active();
    sess.activeRunId = runId;
    if (contextEntities) {
      sess.contextEntities = { ...sess.contextEntities, ...contextEntities };
    }
    sess.updatedAt = Date.now();
    this.save();
  }

  setFollowup(runId) {
    const sess = this.active();
    sess.followupRunId = runId;
    this.save();
  }
}
