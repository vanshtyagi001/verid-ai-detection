import {
  FilesetResolver,
  FaceLandmarker,
} from "https://cdn.jsdelivr.net/npm/@mediapipe/tasks-vision@0.10.14";
import { MicDigitRecorder } from "/static/audio.js";
import {
  BlinkCounter,
  HeadTurnDetector,
  LipActivityDetector,
  computeEAR,
  computeHeadPoseDegrees,
  computeLipAudioSync,
  computeMAR,
  computeYawRatio,
  extractBlendshapeScores,
} from "/static/liveness.js";

const video = document.getElementById("webcam");
const overlay = document.getElementById("overlay");
const ctx = overlay.getContext("2d");

const startBtn = document.getElementById("startBtn");
const timerBadge = document.getElementById("timerBadge");
const statusBanner = document.getElementById("statusBanner");
const sessionIdLabel = document.getElementById("sessionIdLabel");
const challengeList = document.getElementById("challengeList");
const verdictBadge = document.getElementById("verdictBadge");
const resultSummary = document.getElementById("resultSummary");
const snapshotStrip = document.getElementById("snapshotStrip");

const confidenceWrap = document.getElementById("confidenceWrap");
const confidenceValue = document.getElementById("confidenceValue");
const confidenceFill = document.getElementById("confidenceFill");
const breakdownList = document.getElementById("breakdownList");
const forensicPanel = document.getElementById("forensicPanel");

const audioHud = document.getElementById("audioHud");
const micMeterFill = document.getElementById("micMeterFill");
const transcriptPreview = document.getElementById("transcriptPreview");
const finishSpeakingBtn = document.getElementById("finishSpeakingBtn");

const attemptTableBody = document.getElementById("attemptTableBody");
const refreshLogBtn = document.getElementById("refreshLogBtn");
const clearLogBtn = document.getElementById("clearLogBtn");
const exportCsvBtn = document.getElementById("exportCsvBtn");
const logSearchInput = document.getElementById("logSearchInput");
const statTotalAttempts = document.getElementById("statTotalAttempts");
const statPassRate = document.getElementById("statPassRate");
const statAvgConfidence = document.getElementById("statAvgConfidence");
const filterButtons = document.querySelectorAll(".btn-filter");

const metricFaces = document.getElementById("metricFaces");
const metricYaw = document.getElementById("metricYaw");
const metricEar = document.getElementById("metricEar");
const metricBlinks = document.getElementById("metricBlinks");
const metricMar = document.getElementById("metricMar");

let faceLandmarker = null;
let stream = null;
let rafId = null;
let timerInterval = null;
let taskTimerInterval = null;
let taskDeadlineMs = 0;
let taskTotalMs = 10000;
let taskRemainingSecs = 10;

let session = null;
let activeIndex = 0;
let stepStates = [];
let stepProofs = [];
let activeDetector = null;
let lastVideoTime = -1;
let digitRecordingStartedAt = 0;
let submitting = false;
let peakYaw = 0.5;
let lipTimeline = [];
let currentFilterVerdict = "";
let loadedAttempts = [];
let searchQuery = "";

const micRecorder = new MicDigitRecorder({
  onLevel: (level) => {
    micMeterFill.style.width = `${Math.round(level * 100)}%`;
  },
  onTranscript: (text) => {
    transcriptPreview.textContent = text ? `Heard: "${text}"` : "Listening for spoken digits...";
  },
});

function setBanner(text, variant = "idle") {
  statusBanner.textContent = text;
  statusBanner.className = `status-banner status-${variant}`;
}

function escapeHtml(text) {
  return String(text ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

function updateLogStats(rows) {
  if (!statTotalAttempts) return;
  statTotalAttempts.textContent = String(rows.length);
  if (!rows.length) {
    statPassRate.textContent = "—";
    statAvgConfidence.textContent = "—";
    return;
  }
  const passCount = rows.filter((r) => r.verdict === "PASS").length;
  const avgConf = rows.reduce((acc, r) => acc + (r.confidence || 0), 0) / rows.length;
  statPassRate.textContent = `${Math.round((passCount / rows.length) * 100)}%`;
  statAvgConfidence.textContent = `${Math.round(avgConf * 100)}%`;
}

function renderAttemptRows() {
  const q = searchQuery.trim().toLowerCase();
  const filtered = q
    ? loadedAttempts.filter(
        (r) =>
          r.session_id.toLowerCase().includes(q) ||
          (r.failure_reason || "").toLowerCase().includes(q) ||
          (r.voice_classification || "").toLowerCase().includes(q)
      )
    : loadedAttempts;

  updateLogStats(filtered);

  if (!filtered.length) {
    attemptTableBody.innerHTML =
      '<tr><td colspan="6" class="attempt-empty">No attempts match the current filter. Run a liveness check above to log a session.</td></tr>';
    return;
  }

  attemptTableBody.innerHTML = filtered
    .map((row, idx) => {
      const dateObj = new Date(row.created_at);
      const timeStr = dateObj.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", second: "2-digit" });
      const verdictCls = row.verdict === "PASS" ? "verdict-pass" : "verdict-fail";
      const verdictLabel = row.verdict === "PASS" ? "Pass" : "Fail";
      const confNum = Math.round(row.confidence * 100);
      const confCls =
        confNum >= 75 ? "conf-high" : confNum >= 50 ? "conf-mid" : "conf-low";
      const voiceStr = row.voice_classification
        ? `${escapeHtml(row.voice_classification)} (${Math.round((row.voice_confidence || 0) * 100)}%)`
        : "—";
      const noteStr = escapeHtml(row.failure_reason || "All 3 challenges passed");

      const stepsHtml = (row.step_results || []).length
        ? row.step_results
            .map((s) => {
              const label = s.passed ? "Pass" : "Fail";
              const extra = s.reason ? escapeHtml(s.reason) : `${Math.round((s.score || 0) * 100)}%`;
              return `<span class="attempt-detail-chip"><strong>${escapeHtml(s.type)}</strong>: ${label} (${extra})</span>`;
            })
            .join("")
        : '<span class="attempt-detail-chip">No step telemetry recorded</span>';

      return `
        <tr class="attempt-row" data-detail-idx="${idx}" aria-expanded="false">
          <td class="mono-muted" title="${escapeHtml(dateObj.toLocaleString())}">${timeStr}</td>
          <td class="mono-muted">${escapeHtml(row.session_id.slice(0, 8))}...</td>
          <td><span class="verdict-cell ${verdictCls}"><span class="verdict-dot" aria-hidden="true"></span>${verdictLabel}</span></td>
          <td>
            <div class="attempt-conf-cell">
              <div class="attempt-conf-bar"><div class="attempt-conf-fill" style="width:${confNum}%"></div></div>
              <span class="conf-pill ${confCls}">${confNum}%</span>
            </div>
          </td>
          <td>${voiceStr}</td>
          <td>${noteStr}</td>
        </tr>
        <tr class="attempt-detail-row hidden" data-detail-panel="${idx}">
          <td colspan="6">
            <div class="attempt-detail-box">${stepsHtml}</div>
          </td>
        </tr>
      `;
    })
    .join("");

  attemptTableBody.querySelectorAll(".attempt-row").forEach((tr) => {
    tr.addEventListener("click", () => {
      const idx = tr.dataset.detailIdx;
      const panel = attemptTableBody.querySelector(`[data-detail-panel="${idx}"]`);
      if (!panel) return;
      const isHidden = panel.classList.toggle("hidden");
      tr.setAttribute("aria-expanded", String(!isHidden));
    });
  });
}

async function loadAttemptLog() {
  const params = new URLSearchParams({ limit: "50" });
  if (currentFilterVerdict) params.set("verdict", currentFilterVerdict);

  try {
    const resp = await fetch(`/api/attempts?${params.toString()}`);
    if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
    const data = await resp.json();
    loadedAttempts = data.attempts || [];
    renderAttemptRows();
  } catch (err) {
    attemptTableBody.innerHTML = `<tr><td colspan="6" class="attempt-empty">Failed to load log: ${escapeHtml(err.message)}</td></tr>`;
  }
}

async function initMediaPipe() {
  if (faceLandmarker) return;
  setBanner("Loading MediaPipe Face Landmarker...", "idle");
  const vision = await FilesetResolver.forVisionTasks(
    "https://cdn.jsdelivr.net/npm/@mediapipe/tasks-vision@0.10.14/wasm"
  );
  faceLandmarker = await FaceLandmarker.createFromOptions(vision, {
    baseOptions: {
      modelAssetPath:
        "https://storage.googleapis.com/mediapipe-models/face_landmarker/face_landmarker/float16/1/face_landmarker.task",
      delegate: "GPU",
    },
    runningMode: "VIDEO",
    numFaces: 2,
    outputFaceBlendshapes: true,
    outputFacialTransformationMatrixes: true,
  });
}

async function ensureWebcamAndMic() {
  if (stream) return;
  stream = await navigator.mediaDevices.getUserMedia({
    video: { width: 640, height: 480, facingMode: "user" },
    audio: true,
  });
  video.srcObject = stream;
  await new Promise((resolve) => {
    video.onloadedmetadata = () => {
      overlay.width = video.videoWidth || 640;
      overlay.height = video.videoHeight || 480;
      resolve();
    };
  });
}

function createDetectorForChallenge(challenge) {
  if (challenge.type === "turn_head") {
    peakYaw = 0.5;
    return new HeadTurnDetector(challenge.params.direction, 280, challenge.params.min_yaw_deg || 18);
  }
  if (challenge.type === "blink_twice") {
    return new BlinkCounter();
  }
  lipTimeline = [];
  return new LipActivityDetector();
}

function startTaskTimer(challenge) {
  if (taskTimerInterval) clearInterval(taskTimerInterval);
  const ttlSec = challenge.ttl_seconds || 10;
  taskTotalMs = ttlSec * 1000;
  taskDeadlineMs = Date.now() + taskTotalMs;
  taskRemainingSecs = ttlSec;

  taskTimerInterval = setInterval(async () => {
    const remMs = Math.max(0, taskDeadlineMs - Date.now());
    taskRemainingSecs = Math.ceil(remMs / 1000);
    const pct = Math.round((remMs / taskTotalMs) * 100);

    const fillEl = document.getElementById("activeTaskTimerFill");
    const secsEl = document.getElementById("activeTaskTimerSecs");
    if (fillEl) {
      fillEl.style.width = `${pct}%`;
      fillEl.classList.toggle("is-urgent", taskRemainingSecs <= 3);
    }
    if (secsEl) secsEl.textContent = `${taskRemainingSecs}s`;

    if (remMs <= 0 && !submitting) {
      clearInterval(taskTimerInterval);
      taskTimerInterval = null;
      stepStates[activeIndex] = "failed";
      stepProofs.push({
        challenge_id: challenge.id,
        type: challenge.type,
        passed: false,
        metrics: { timeout_reason: `Task '${challenge.type}' timed out after ${ttlSec}s` },
      });
      renderChallenges();
      const audioPayload = challenge.type === "read_digits" ? await micRecorder.stop() : { audioBase64: null, transcript: null };
      await submitFinalVerification(audioPayload);
    }
  }, 200);
}

async function enterChallengeStep(index) {
  const ch = session.challenges[index];
  activeDetector = createDetectorForChallenge(ch);
  startTaskTimer(ch);

  if (ch.type === "read_digits") {
    audioHud.classList.remove("hidden");
    transcriptPreview.textContent = "Listening for spoken digits...";
    digitRecordingStartedAt = performance.now();
    await micRecorder.start(stream);
  } else {
    audioHud.classList.add("hidden");
  }
}

function renderChallenges() {
  challengeList.innerHTML = "";
  session.challenges.forEach((ch, idx) => {
    const state = stepStates[idx];
    const li = document.createElement("li");
    li.className = "challenge-item";
    if (idx === activeIndex && state === "pending") li.classList.add("is-active");
    if (state === "passed") li.classList.add("is-passed");

    const badgeClass =
      state === "passed"
        ? "badge-pass"
        : state === "failed"
        ? "badge-fail"
        : idx === activeIndex
        ? "badge-active"
        : "badge-muted";
    const badgeText =
      state === "passed" ? "Passed" : state === "failed" ? "Timed out" : idx === activeIndex ? "Active" : "Pending";

    const isActive = idx === activeIndex && state === "pending";
    const timerMarkup = isActive
      ? `<div class="task-timer-wrap">
           <div class="task-timer-track"><div id="activeTaskTimerFill" class="task-timer-fill"></div></div>
           <span id="activeTaskTimerSecs" class="task-timer-secs">${ch.ttl_seconds || 10}s</span>
         </div>`
      : "";

    li.innerHTML = `
      <div class="challenge-row-top">
        <div>
          <div class="challenge-title">${idx + 1}. ${escapeHtml(ch.instruction)}</div>
          <div class="challenge-sub">Limit: ${ch.ttl_seconds || 10}s</div>
        </div>
        <span class="badge ${badgeClass}">${badgeText}</span>
      </div>
      ${timerMarkup}
    `;
    challengeList.appendChild(li);
  });
}

function captureSnapshot(label) {
  const snapCanvas = document.createElement("canvas");
  snapCanvas.width = 240;
  snapCanvas.height = 180;
  const snapCtx = snapCanvas.getContext("2d");
  snapCtx.drawImage(video, 0, 0, snapCanvas.width, snapCanvas.height);

  const dataUrl = snapCanvas.toDataURL("image/jpeg", 0.7);
  const img = document.createElement("img");
  img.src = dataUrl;
  img.alt = label;
  img.title = label;
  img.className = "snapshot-thumb";
  snapshotStrip.appendChild(img);
  return dataUrl;
}

function renderForensicPanel(analysis) {
  if (!forensicPanel || !analysis || !Object.keys(analysis).length) return;
  const items = [];
  const hp = analysis.head_pose;
  if (hp && hp.peak_yaw_deg != null) {
    items.push(["3D Head Yaw", `${hp.peak_yaw_deg}° (roll ${hp.max_roll_deg}°)`]);
  }
  const bp = analysis.blink_physics;
  if (bp && bp.blink_count != null) {
    const dur = bp.avg_duration_ms ? `${bp.avg_duration_ms} ms avg` : "checked";
    items.push(["Blink Physics", `${bp.blink_count} blinks · ${dur}`]);
  }
  const ss = analysis.speech_sync;
  if (ss) {
    if (ss.expected_digits) {
      items.push(["Digits Heard", `${ss.heard_digits || "none"} (expected ${ss.expected_digits})`]);
    }
    if (ss.lip_audio_sync != null) {
      items.push(["Lip-Audio Sync", `${Math.round(ss.lip_audio_sync * 100)}% co-activity`]);
    }
  }
  const vf = analysis.voice_forensics;
  if (vf && vf.classification) {
    items.push(["Acoustic Verdict", `${vf.classification} (${Math.round(vf.confidence * 100)}%)`]);
    items.push(["Pitch / Jitter", `${vf.f0_mean_hz || 0} Hz · jitter ${vf.pitch_jitter}`]);
    items.push(["Shimmer / MFCC Var", `${vf.shimmer} · var ${vf.mfcc_var}`]);
  }

  if (!items.length) return;
  forensicPanel.classList.remove("hidden");
  forensicPanel.innerHTML = items
    .map(
      ([k, v]) => `
        <div class="forensic-item">
          <span class="forensic-key">${escapeHtml(k)}</span>
          <span class="forensic-val">${escapeHtml(v)}</span>
        </div>
      `
    )
    .join("");
}

function renderVerificationResult(res) {
  const pct = Math.round(res.confidence * 100);
  confidenceWrap.classList.remove("hidden");
  confidenceValue.textContent = `${pct}%`;
  confidenceFill.style.width = `${pct}%`;

  breakdownList.innerHTML = (res.step_results || [])
    .map((step) => {
      const icon = step.passed ? "Pass" : "Fail";
      const detail = step.reason || `${Math.round(step.score * 100)}%`;
      return `<li class="breakdown-item"><span>${escapeHtml(step.type)}</span><span>${icon} (${escapeHtml(detail)})</span></li>`;
    })
    .join("");

  renderForensicPanel(res.analysis);
}

async function stopSession(verdictText, summaryText, badgeClass) {
  if (rafId) {
    cancelAnimationFrame(rafId);
    rafId = null;
  }
  if (timerInterval) {
    clearInterval(timerInterval);
    timerInterval = null;
  }
  if (taskTimerInterval) {
    clearInterval(taskTimerInterval);
    taskTimerInterval = null;
  }
  await micRecorder.stop();
  audioHud.classList.add("hidden");
  verdictBadge.className = `badge ${badgeClass}`;
  verdictBadge.textContent = verdictText;
  resultSummary.textContent = summaryText;
  startBtn.disabled = false;
  startBtn.textContent = "Run Another Check";
}

async function submitFinalVerification(audioPayload = { audioBase64: null, transcript: null }) {
  if (submitting || !session) return;
  submitting = true;
  finishSpeakingBtn.disabled = true;
  if (taskTimerInterval) {
    clearInterval(taskTimerInterval);
    taskTimerInterval = null;
  }
  setBanner("Running forensic verification on server...", "idle");

  try {
    const resp = await fetch("/api/liveness/verify", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        session_id: session.session_id,
        step_proofs: stepProofs,
        audio_base64: audioPayload.audioBase64,
        transcript: audioPayload.transcript,
      }),
    });
    if (!resp.ok) {
      const err = await resp.json().catch(() => ({}));
      throw new Error(err.detail || `HTTP ${resp.status}`);
    }

    const res = await resp.json();
    renderVerificationResult(res);
    const isPass = res.verdict === "PASS";
    setBanner(
      isPass
        ? `Liveness Verified (${Math.round(res.confidence * 100)}% confidence)`
        : `Verification Failed: ${res.failure_reason || "Check failed"}`,
      isPass ? "pass" : "fail"
    );
    await stopSession(
      `${res.verdict} (${Math.round(res.confidence * 100)}%)`,
      res.failure_reason || "All visual, lip-sync, and acoustic forensic checks passed.",
      isPass ? "badge-pass" : "badge-fail"
    );
    await loadAttemptLog();
  } catch (err) {
    setBanner(`Verification error: ${err.message}`, "fail");
    await stopSession("Error", err.message, "badge-fail");
  } finally {
    submitting = false;
    finishSpeakingBtn.disabled = false;
  }
}

function startCountdown(expiresAtIso) {
  const deadline = new Date(expiresAtIso).getTime();
  timerInterval = setInterval(async () => {
    const remaining = Math.max(0, Math.ceil((deadline - Date.now()) / 1000));
    timerBadge.textContent = `${remaining}s total`;
    if (remaining <= 0 && !submitting) {
      clearInterval(timerInterval);
      timerInterval = null;
      const audioPayload = await micRecorder.stop();
      await submitFinalVerification(audioPayload);
    }
  }, 250);
}

function drawFaceBox(landmarks) {
  ctx.clearRect(0, 0, overlay.width, overlay.height);
  if (!landmarks) return;
  let minX = 1, minY = 1, maxX = 0, maxY = 0;
  for (const pt of landmarks) {
    if (pt.x < minX) minX = pt.x;
    if (pt.y < minY) minY = pt.y;
    if (pt.x > maxX) maxX = pt.x;
    if (pt.y > maxY) maxY = pt.y;
  }
  ctx.strokeStyle = "#5bf6bb";
  ctx.lineWidth = 2.5;
  ctx.strokeRect(
    minX * overlay.width,
    minY * overlay.height,
    (maxX - minX) * overlay.width,
    (maxY - minY) * overlay.height
  );
}

async function completeReadDigitsStep(challenge) {
  if (submitting) return;
  const audioPayload = await micRecorder.stop();
  const lipAudioSync = computeLipAudioSync(lipTimeline, audioPayload.rmsTimeline);
  const snap = captureSnapshot(challenge.type);
  stepStates[activeIndex] = "passed";
  stepProofs.push({
    challenge_id: challenge.id,
    type: challenge.type,
    passed: true,
    metrics: {
      mar_active_frames: activeDetector.activeFrames,
      lip_audio_sync: lipAudioSync,
    },
    snapshot_base64: snap,
  });
  activeIndex += 1;
  renderChallenges();

  if (activeIndex >= session.challenges.length) {
    await submitFinalVerification(audioPayload);
    return;
  }

  await enterChallengeStep(activeIndex);
  renderChallenges();
  rafId = requestAnimationFrame(detectionLoop);
}

async function detectionLoop() {
  if (!session || activeIndex >= session.challenges.length || submitting) return;

  if (video.currentTime !== lastVideoTime) {
    lastVideoTime = video.currentTime;
    const nowMs = performance.now();
    const result = faceLandmarker.detectForVideo(video, nowMs);
    const faces = result.faceLandmarks || [];
    metricFaces.textContent = String(faces.length);

    if (faces.length === 0) {
      ctx.clearRect(0, 0, overlay.width, overlay.height);
      setBanner("No face detected — please center yourself in good lighting.", "warn");
    } else if (faces.length > 1) {
      ctx.clearRect(0, 0, overlay.width, overlay.height);
      setBanner("Multiple faces detected — only one person should be on camera.", "warn");
    } else {
      const lm = faces[0];
      drawFaceBox(lm);

      const yawRatio = computeYawRatio(lm);
      const ear = computeEAR(lm);
      const mar = computeMAR(lm);
      const pose = computeHeadPoseDegrees(result.facialTransformationMatrixes?.[0]?.data);
      const blendshapes = extractBlendshapeScores(result.faceBlendshapes?.[0]);

      metricYaw.textContent = pose ? `${pose.yawDeg.toFixed(1)}°` : yawRatio.toFixed(2);
      metricEar.textContent = ear.toFixed(2);
      metricMar.textContent = (blendshapes.jawOpen ?? mar).toFixed(2);

      const current = session.challenges[activeIndex];
      setBanner(`Step ${activeIndex + 1}/3: ${current.instruction} · ${taskRemainingSecs}s`, "idle");

      if (current.type === "read_digits") {
        const jawVal = blendshapes.jawOpen ?? mar;
        lipTimeline.push({ t: Math.round(nowMs), val: jawVal });
        const lipActive = activeDetector.update(mar, blendshapes.jawOpen);
        const elapsedMs = nowMs - digitRecordingStartedAt;
        const digitCount = (micRecorder.transcript.match(/\d/g) || []).length;
        if (lipActive && ((digitCount >= 4 && elapsedMs >= 2600) || elapsedMs >= 4800)) {
          await completeReadDigitsStep(current);
          return;
        }
      } else {
        let stepPassed = false;
        let metrics = {};

        if (current.type === "turn_head") {
          if (current.params.direction === "left") {
            peakYaw = Math.max(peakYaw, yawRatio);
          } else {
            peakYaw = Math.min(peakYaw, yawRatio);
          }
          stepPassed = activeDetector.update(yawRatio, pose, nowMs);
          metrics = {
            peak_yaw: Number(peakYaw.toFixed(3)),
            peak_yaw_deg: Number(activeDetector.peakYawDeg.toFixed(1)),
            max_roll_deg: Number(activeDetector.maxRollDeg.toFixed(1)),
            hold_ms: activeDetector.holdDurationMs,
          };
        } else if (current.type === "blink_twice") {
          const blinks = activeDetector.update(ear, blendshapes, nowMs);
          metricBlinks.textContent = `${Math.min(blinks, 2)} / 2`;
          stepPassed = blinks >= (current.params.required_blinks || 2);
          metrics = {
            blink_count: blinks,
            blink_durations_ms: activeDetector.durationsMs,
            min_ear: Number(activeDetector.minEar.toFixed(3)),
          };
        }

        if (stepPassed) {
          const snap = captureSnapshot(current.type);
          stepStates[activeIndex] = "passed";
          stepProofs.push({
            challenge_id: current.id,
            type: current.type,
            passed: true,
            metrics,
            snapshot_base64: snap,
          });
          activeIndex += 1;
          renderChallenges();

          if (activeIndex >= session.challenges.length) {
            await submitFinalVerification();
            return;
          }

          await enterChallengeStep(activeIndex);
          renderChallenges();
        }
      }
    }
  }

  rafId = requestAnimationFrame(detectionLoop);
}

finishSpeakingBtn.addEventListener("click", async () => {
  if (!session || activeIndex >= session.challenges.length) return;
  const current = session.challenges[activeIndex];
  if (current.type === "read_digits") {
    await completeReadDigitsStep(current);
  }
});

filterButtons.forEach((btn) => {
  btn.addEventListener("click", () => {
    filterButtons.forEach((b) => b.classList.remove("is-active"));
    btn.classList.add("is-active");
    currentFilterVerdict = btn.dataset.verdict || "";
    loadAttemptLog();
  });
});

refreshLogBtn.addEventListener("click", () => loadAttemptLog());

if (clearLogBtn) {
  clearLogBtn.addEventListener("click", async () => {
    if (!loadedAttempts.length) return;
    if (!window.confirm("Clear all logged liveness attempts?")) return;
    try {
      const resp = await fetch("/api/attempts", { method: "DELETE" });
      if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
      loadedAttempts = [];
      renderAttemptRows();
    } catch (err) {
      setBanner(`Failed to clear logs: ${escapeHtml(err.message)}`, "fail");
    }
  });
}

if (logSearchInput) {
  logSearchInput.addEventListener("input", (e) => {
    searchQuery = e.target.value || "";
    renderAttemptRows();
  });
}

if (exportCsvBtn) {
  exportCsvBtn.addEventListener("click", () => {
    const header = ["id", "created_at", "session_id", "verdict", "confidence", "voice_classification", "failure_reason"];
    const lines = [
      header.join(","),
      ...loadedAttempts.map((r) =>
        [
          r.id,
          r.created_at,
          r.session_id,
          r.verdict,
          r.confidence,
          r.voice_classification || "",
          `"${String(r.failure_reason || "").replace(/"/g, '""')}"`,
        ].join(",")
      ),
    ];
    const blob = new Blob([lines.join("\n")], { type: "text/csv;charset=utf-8;" });
    const url = URL.createObjectURL(blob);
    const link = document.createElement("a");
    link.href = url;
    link.download = "verid-attempt-log.csv";
    link.click();
    URL.revokeObjectURL(url);
  });
}

startBtn.addEventListener("click", async () => {
  startBtn.disabled = true;
  startBtn.textContent = "Starting...";
  snapshotStrip.innerHTML = "";
  confidenceWrap.classList.add("hidden");
  if (forensicPanel) forensicPanel.classList.add("hidden");
  metricBlinks.textContent = "0 / 2";
  verdictBadge.className = "badge badge-active";
  verdictBadge.textContent = "In Progress";
  resultSummary.textContent = "Complete each challenge before its task timer expires.";

  try {
    await ensureWebcamAndMic();
    await initMediaPipe();

    const resp = await fetch("/api/liveness/start", { method: "POST" });
    if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
    session = await resp.json();

    sessionIdLabel.textContent = `Session: ${session.session_id.slice(0, 8)}...`;
    activeIndex = 0;
    stepStates = session.challenges.map(() => "pending");
    stepProofs = [];
    await enterChallengeStep(0);

    renderChallenges();
    startCountdown(session.expires_at);
    rafId = requestAnimationFrame(detectionLoop);
  } catch (err) {
    let friendly = err.message;
    if (err.name === "NotAllowedError" || err.name === "PermissionDeniedError") {
      friendly = "Camera/microphone permission denied. Allow access in your browser address bar and retry.";
    } else if (err.name === "NotFoundError") {
      friendly = "No camera or microphone found. Connect a webcam/mic and retry.";
    }
    setBanner(`Failed to start: ${friendly}`, "fail");
    await stopSession("Error", friendly, "badge-fail");
  }
});

loadAttemptLog();
