export const actions = {
  walk: { title: "Take a short walk", minutes: 10 },
  reset: { title: "Take a screen-free reset", minutes: 5 },
  unwind: { title: "Unwind on purpose", minutes: 20 },
  read: { title: "Read a few pages", minutes: 10 },
  stretch: { title: "Stretch and refill my water", minutes: 5 },
};

export const habits = {
  scroll: {
    label: "Scrolling during study breaks",
    prompt: "If a break usually turns into a scroll, pick a short break with a clear end.",
    swaps: ["walk", "stretch"],
  },
  video: {
    label: "Watching videos longer than planned",
    prompt: "Decide what you will do between videos, or set aside a specific time to unwind.",
    swaps: ["read", "unwind"],
  },
  game: {
    label: "Gaming longer than planned",
    prompt: "Give leisure its own time window and choose one short activity for after it.",
    swaps: ["unwind", "walk"],
  },
  checks: {
    label: "Checking my phone while working",
    prompt: "Before checking your phone, try a short screen-free action.",
    swaps: ["reset", "stretch"],
  },
};

export function installPauseTimer(clock, toggle, clear, status) {
  const duration = 60_000;
  let remaining = duration;
  let until = 0;
  let interval;

  function render() {
    const seconds = Math.ceil(remaining / 1000);
    clock.textContent = Math.floor(seconds / 60) + ":" + String(seconds % 60).padStart(2, "0");
    toggle.textContent = until ? "Pause timer" : remaining && remaining < duration ? "Resume pause" : "Start pause";
  }

  function stop() {
    window.clearInterval(interval);
    until = 0;
  }

  function tick() {
    remaining = Math.max(0, until - Date.now());
    if (!remaining) {
      stop();
      status.textContent = "Pause complete. Choose one small action to do next.";
    }
    render();
  }

  toggle.addEventListener("click", () => {
    status.textContent = "";
    if (until) {
      remaining = Math.max(0, until - Date.now());
      stop();
    } else {
      remaining ||= duration;
      until = Date.now() + remaining;
      interval = window.setInterval(tick, 200);
    }
    render();
  });

  clear.addEventListener("click", () => {
    stop();
    remaining = duration;
    status.textContent = "";
    render();
  });
}
