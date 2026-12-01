/**
 * Scroll-activated interactive preview for the Self-service live check section.
 */

const previewRoot = document.getElementById("selfServicePreview");
const meetingRoot = document.getElementById("meetingPreview");

if (previewRoot) {
  initSelfServicePreview(previewRoot);
}

if (meetingRoot) {
  initMeetingPreview(meetingRoot);
}

function randomFourDigits() {
  return Array.from({ length: 4 }, () => Math.floor(Math.random() * 10)).join(" ");
}

function initSelfServicePreview(root) {
  const steps = Array.from(root.querySelectorAll(".ss-step"));
  const statusEl = root.querySelector("#ssStatusText");
  const confFillEl = root.querySelector("#ssConfidenceFill");
  const confPctEl = root.querySelector("#ssConfidencePct");
  const logNoteEl = root.querySelector("#ssLogNote");
  const digitsLabelEl = root.querySelector("#ssDigitsLabel");

  const reducedMotion = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  let timerId = null;
  let phase = 0; // 0: step 0 active, 1: step 1 active, 2: step 2 active, 3: all done + pass

  const stepDoneLabels = ["Yaw +0.72", "2 / 2 blinks", "Human · 94%"];
  const stepActiveLabels = ["Tracking yaw...", "Waiting for 2 blinks...", "Analyzing PCM audio..."];

  function renderPhase(p) {
    phase = p;
    steps.forEach((step, idx) => {
      const stateEl = step.querySelector(".panel-state");
      step.classList.remove("is-active", "is-done");

      if (p === 3 || idx < p) {
        step.classList.add("is-done");
        if (stateEl) {
          stateEl.textContent = stepDoneLabels[idx];
          stateEl.classList.add("state-ok");
        }
      } else if (idx === p) {
        step.classList.add("is-active");
        if (stateEl) {
          stateEl.textContent = stepActiveLabels[idx];
          stateEl.classList.remove("state-ok");
        }
      } else if (stateEl) {
        stateEl.textContent = "Pending";
        stateEl.classList.remove("state-ok");
      }
    });

    if (p === 3) {
      if (statusEl) statusEl.textContent = "PASS · Verified";
      if (confFillEl) confFillEl.style.width = "94%";
      if (confPctEl) confPctEl.textContent = "94%";
      if (logNoteEl) logNoteEl.textContent = "Logged to Attempt Log · Single-use token consumed";
    } else {
      const pct = p === 0 ? 18 : p === 1 ? 52 : 76;
      if (statusEl) statusEl.textContent = `Step ${p + 1} of 3`;
      if (confFillEl) confFillEl.style.width = `${pct}%`;
      if (confPctEl) confPctEl.textContent = `${pct}%`;
      if (logNoteEl) logNoteEl.textContent = "Awaiting all 3 proofs...";
    }
  }

  function scheduleNext() {
    const delay = phase === 3 ? 2800 : 1900;
    timerId = setTimeout(() => {
      let next = (phase + 1) % 4;
      if (next === 0 && digitsLabelEl) {
        digitsLabelEl.textContent = `Read digits: ${randomFourDigits()}`;
      }
      renderPhase(next);
      scheduleNext();
    }, delay);
  }

  // Click any step to inspect it interactively
  steps.forEach((step, idx) => {
    step.addEventListener("click", () => {
      if (timerId) clearTimeout(timerId);
      renderPhase(idx);
      if (!reducedMotion) scheduleNext();
    });
  });

  if (reducedMotion) {
    renderPhase(3);
    return;
  }

  renderPhase(0);
  const observer = new IntersectionObserver(
    (entries) => {
      for (const entry of entries) {
        if (entry.isIntersecting) {
          if (!timerId) scheduleNext();
        } else if (timerId) {
          clearTimeout(timerId);
          timerId = null;
        }
      }
    },
    { threshold: 0.3 }
  );
  observer.observe(root);
}

function initMeetingPreview(root) {
  const guestSvg = root.querySelector("#mtGuestAvatar");
  const handSvg = root.querySelector("#mtHandIcon");
  const taskTextEl = root.querySelector("#mtTaskText");
  const taskTimerEl = root.querySelector("#mtTaskTimer");
  const progressFillEl = root.querySelector("#mtTaskProgressFill");
  const challengeStateEl = root.querySelector("#mtChallengeState");
  const voiceStateEl = root.querySelector("#mtVoiceState");
  const voiceBarsEl = root.querySelector("#mtVoiceBars");

  const fingersEls = Array.from(root.querySelectorAll(".mt-finger"));
  const reducedMotion = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  const scenarios = [
    {
      task: "Task: Show 4 fingers",
      timer: "12s",
      progress: "78%",
      challengeState: "4 fingers verified",
      voiceState: "Natural · 93%",
      fingers: 4,
      mode: "hand",
    },
    {
      task: "Task: Turn head left",
      timer: "10s",
      progress: "64%",
      challengeState: "Yaw +0.73 verified",
      voiceState: "Natural · 92%",
      fingers: 0,
      mode: "turn-left",
    },
    {
      task: "Task: Blink twice",
      timer: "11s",
      progress: "70%",
      challengeState: "2 / 2 blinks verified",
      voiceState: "Natural · 94%",
      fingers: 0,
      mode: "blink",
    },
    {
      task: "Task: Say 8 2 4 6",
      timer: "14s",
      progress: "90%",
      challengeState: "Digits matched",
      voiceState: "Sampling speech...",
      fingers: 0,
      mode: "speaking",
    },
    {
      task: "Task: Show 2 fingers",
      timer: "13s",
      progress: "84%",
      challengeState: "2 fingers verified",
      voiceState: "Natural · 95%",
      fingers: 2,
      mode: "hand",
    },
    {
      task: "Task: Turn head right",
      timer: "09s",
      progress: "58%",
      challengeState: "Yaw -0.70 verified",
      voiceState: "Natural · 92%",
      fingers: 0,
      mode: "turn-right",
    },
    {
      task: "Task: Nod head once",
      timer: "12s",
      progress: "76%",
      challengeState: "Pitch delta verified",
      voiceState: "Natural · 93%",
      fingers: 0,
      mode: "nod",
    },
  ];

  let idx = 0;
  let timerId = null;

  function renderScenario(i) {
    const s = scenarios[i];
    if (taskTextEl) taskTextEl.textContent = s.task;
    if (taskTimerEl) taskTimerEl.textContent = s.timer;
    if (progressFillEl) progressFillEl.style.width = s.progress;
    if (challengeStateEl) challengeStateEl.textContent = s.challengeState;
    if (voiceStateEl) voiceStateEl.textContent = s.voiceState;

    if (handSvg) handSvg.classList.toggle("is-visible", s.fingers > 0);
    fingersEls.forEach((f, fIdx) => {
      f.classList.toggle("is-curled", fIdx >= s.fingers);
    });
    if (guestSvg) {
      guestSvg.classList.toggle("is-turn-right", s.mode === "turn-right");
      guestSvg.classList.toggle("is-turn-left", s.mode === "turn-left");
      guestSvg.classList.toggle("is-blink", s.mode === "blink");
      guestSvg.classList.toggle("is-nod", s.mode === "nod");
      guestSvg.classList.toggle("is-speaking", s.mode === "speaking");
    }
    if (voiceBarsEl) voiceBarsEl.classList.toggle("is-sampling", s.mode === "speaking");
  }

  function schedule() {
    timerId = setTimeout(() => {
      idx = (idx + 1) % scenarios.length;
      renderScenario(idx);
      schedule();
    }, 2800);
  }

  renderScenario(0);
  if (reducedMotion) return;

  const observer = new IntersectionObserver(
    (entries) => {
      for (const entry of entries) {
        if (entry.isIntersecting) {
          if (!timerId) schedule();
        } else if (timerId) {
          clearTimeout(timerId);
          timerId = null;
        }
      }
    },
    { threshold: 0.3 }
  );
  observer.observe(root);
}
