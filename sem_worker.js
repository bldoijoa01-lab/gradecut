// Web Worker for background warming of SemCore models
importScripts("sem_core.js");
self.onmessage = function (e) {
  const { tasks } = e.data || {};
  if (!Array.isArray(tasks)) return;
  const done = [];
  for (const t of tasks) {
    try {
      const M = self.SemCore.semModel(t.mid, t.fin || null, { pen: t.pen || null });
      if (M) done.push(t.mid.id);
    } catch {}
  }
  self.postMessage({ type: "warmed", done });
};
