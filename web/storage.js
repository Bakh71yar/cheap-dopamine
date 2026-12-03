const prefix = "cheap-dopamine:v1:";

function usableCompleted(completed, blocks) {
  if (!Array.isArray(completed)) return [];
  const goals = new Set(blocks.map((block) => block?.ref).filter((ref) => typeof ref === "string" && /^g[1-8]$/.test(ref)));
  return [...new Set(completed)].filter((ref) => goals.has(ref));
}

export function planStorage(storage, uid) {
  const key = prefix + (uid ? "account:" + encodeURIComponent(uid) : "guest");
  return {
    load() {
      try {
        const value = JSON.parse(storage.getItem(key));
        const blocks = value?.plan?.schedule?.blocks;
        if (!value?.profile || !Array.isArray(blocks)) return null;
        return { ...value, completed: usableCompleted(value.completed, blocks) };
      } catch {
        return null;
      }
    },
    save(profile, plan, completed) {
      storage.setItem(key, JSON.stringify({ profile, plan, completed: usableCompleted(completed, plan.schedule.blocks) }));
    },
    clear() {
      storage.removeItem(key);
    },
  };
}
