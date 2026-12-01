import {
  FilesetResolver,
  FaceLandmarker,
  HandLandmarker,
} from "https://cdn.jsdelivr.net/npm/@mediapipe/tasks-vision@0.10.14";
import { encodeWavBase64, MicDigitRecorder } from "/static/audio.js";
import { FingerCountDetector, countExtendedFingers } from "/static/gestures.js";
import {
  BlinkCounter,
  HeadTurnDetector,
  LipActivityDetector,
  computeEAR,
  computeMAR,
  computeYawRatio,
} from "/static/liveness.js";

const params = new URLSearchParams(window.location.search);
const roomId = params.get("room");
const role = params.get("role") === "guest" ? "guest" : "host";

const lobbySection = document.getElementById("lobbySection");
const activeMeetingSection = document.getElementById("activeMeetingSection");
const roomStatusBadge = document.getElementById("roomStatusBadge");
const copyInviteBtn = document.getElementById("copyInviteBtn");

const createRoomBtn = document.getElementById("createRoomBtn");
const joinRoomForm = document.getElementById("joinRoomForm");
const joinRoomInput = document.getElementById("joinRoomInput");

const remoteVideo = document.getElementById("remoteVideo");
const localVideo = document.getElementById("localVideo");
const remotePlaceholder = document.getElementById("remotePlaceholder");

const meetingChallengeOverlay = document.getElementById("meetingChallengeOverlay");
const overlayTaskText = document.getElementById("overlayTaskText");
const overlayTaskTimer = document.getElementById("overlayTaskTimer");
const overlayProgressFill = document.getElementById("overlayProgressFill");

const toggleMicBtn = document.getElementById("toggleMicBtn");
const toggleCamBtn = document.getElementById("toggleCamBtn");
const leaveCallBtn = document.getElementById("leaveCallBtn");

const hostControlsCard = document.getElementById("hostControlsCard");
const autoRandomToggle = document.getElementById("autoRandomToggle");
const sendRandomBtn = document.getElementById("sendRandomBtn");
const customPromptForm = document.getElementById("customPromptForm");
const customPromptInput = document.getElementById("customPromptInput");

const guestTaskCard = document.getElementById("guestTaskCard");
const guestTaskBadge = document.getElementById("guestTaskBadge");
const guestTaskInstruction = document.getElementById("guestTaskInstruction");
const guestLiveMetric = document.getElementById("guestLiveMetric");

const voiceMonitorStatus = document.getElementById("voiceMonitorStatus");
const voiceMonitorText = document.getElementById("voiceMonitorText");
const meetingEventFeed = document.getElementById("meetingEventFeed");

let ws = null;
let pc = null;
let localStream = null;
let faceLandmarker = null;
let handLandmarker = null;
let autoTimer = null;
let challengeInterval = null;
let activeChallenge = null;
let guestDetector = null;
let guestRafId = null;
let passiveCtx = null;

const micRecorder = new MicDigitRecorder();

function escapeHtml(text) {
  return String(text ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;");
}

function appendFeedItem(title, statusText, isPass) {
  if (meetingEventFeed.querySelector(".challenge-empty")) {
    meetingEventFeed.innerHTML = "";
  }
  const item = document.createElement("div");
  item.className = "meeting-feed-item";
  const dotCls = isPass === true ? "verdict-pass" : isPass === false ? "verdict-fail" : "";
  item.innerHTML = `
    <span class="meeting-feed-title">${escapeHtml(title)}</span>
    <span class="verdict-cell ${dotCls}">
      ${dotCls ? '<span class="verdict-dot" aria-hidden="true"></span>' : ""}
      ${escapeHtml(statusText)}
    </span>
  `;
  meetingEventFeed.prepend(item);
}

// Lobby handlers
if (createRoomBtn) {
  createRoomBtn.addEventListener("click", async () => {
    createRoomBtn.disabled = true;
    try {
      const resp = await fetch("/api/meeting/create", { method: "POST" });
      const data = await resp.json();
      window.location.href = data.host_url;
    } catch {
      createRoomBtn.disabled = false;
    }
  });
}

if (joinRoomForm) {
  joinRoomForm.addEventListener("submit", (e) => {
    e.preventDefault();
    const code = joinRoomInput.value.trim();
    if (!code) return;
    window.location.href = `/meeting?room=${encodeURIComponent(code)}&role=guest`;
  });
}

if (roomId) {
  startMeetingRoom();
}

async function startMeetingRoom() {
  lobbySection.classList.add("hidden");
  activeMeetingSection.classList.remove("hidden");
  roomStatusBadge.textContent = `${roomId} (${role})`;

  if (role === "host") {
    hostControlsCard.classList.remove("hidden");
    copyInviteBtn.classList.remove("hidden");
    copyInviteBtn.addEventListener("click", async () => {
      const inviteUrl = `${window.location.origin}/meeting?room=${encodeURIComponent(roomId)}&role=guest`;
      await navigator.clipboard.writeText(inviteUrl);
      copyInviteBtn.textContent = "Copied!";
      setTimeout(() => {
        copyInviteBtn.textContent = "Copy Guest Link";
      }, 1800);
    });
  } else {
    guestTaskCard.classList.remove("hidden");
  }

  try {
    localStream = await navigator.mediaDevices.getUserMedia({
      video: { width: 640, height: 480, facingMode: "user" },
      audio: true,
    });
    localVideo.srcObject = localStream;
  } catch (err) {
    remotePlaceholder.textContent = `Camera/mic unavailable: ${err.message}`;
    return;
  }

  setupCallControls();
  connectWebSocket();
  loadInitialEvents();

  if (role === "guest") {
    initGuestDetectors();
    startPassiveVoiceSampler();
  }
}

function setupCallControls() {
  toggleMicBtn.addEventListener("click", () => {
    const track = localStream?.getAudioTracks()[0];
    if (!track) return;
    track.enabled = !track.enabled;
    toggleMicBtn.textContent = track.enabled ? "Mute Mic" : "Unmute Mic";
  });

  toggleCamBtn.addEventListener("click", () => {
    const track = localStream?.getVideoTracks()[0];
    if (!track) return;
    track.enabled = !track.enabled;
    toggleCamBtn.textContent = track.enabled ? "Hide Camera" : "Show Camera";
  });

  leaveCallBtn.addEventListener("click", () => {
    if (ws) ws.close();
    if (pc) pc.close();
    if (passiveCtx) passiveCtx.close();
    localStream?.getTracks().forEach((t) => t.stop());
    window.location.href = "/meeting";
  });
}

async function loadInitialEvents() {
  try {
    const resp = await fetch(`/api/meeting/${encodeURIComponent(roomId)}/events?limit=20`);
    if (!resp.ok) return;
    const data = await resp.json();
    for (const ev of [...(data.events || [])].reverse()) {
      const ok = ev.verdict === "PASS" || ev.verdict === "HUMAN";
      const pct = ev.confidence != null ? ` · ${Math.round(ev.confidence * 100)}%` : "";
      appendFeedItem(ev.prompt, `${ev.verdict}${pct}`, ok);
    }
  } catch {
    // Non-blocking
  }
}

function createPeerConnection() {
  if (pc) pc.close();
  pc = new RTCPeerConnection({
    iceServers: [{ urls: "stun:stun.l.google.com:19302" }],
  });

  localStream.getTracks().forEach((track) => pc.addTrack(track, localStream));

  pc.ontrack = (event) => {
    remoteVideo.srcObject = event.streams[0];
    remotePlaceholder.classList.add("hidden");
  };

  pc.onicecandidate = (event) => {
    if (event.candidate && ws?.readyState === WebSocket.OPEN) {
      ws.send(JSON.stringify({ type: "ice-candidate", candidate: event.candidate }));
    }
  };
}

function connectWebSocket() {
  const proto = window.location.protocol === "https:" ? "wss:" : "ws:";
  ws = new WebSocket(`${proto}//${window.location.host}/ws/meeting/${encodeURIComponent(roomId)}/${role}`);

  ws.onopen = () => {
    if (role === "host") {
      scheduleAutoChallenge();
    }
  };

  ws.onmessage = async (event) => {
    const msg = JSON.parse(event.data);

    if (msg.type === "peer_joined" || msg.type === "peer_present") {
      if (role === "host") {
        createPeerConnection();
        const offer = await pc.createOffer();
        await pc.setLocalDescription(offer);
        ws.send(JSON.stringify({ type: "offer", sdp: offer }));
      }
    } else if (msg.type === "offer" && role === "guest") {
      createPeerConnection();
      await pc.setRemoteDescription(new RTCSessionDescription(msg.sdp));
      const answer = await pc.createAnswer();
      await pc.setLocalDescription(answer);
      ws.send(JSON.stringify({ type: "answer", sdp: answer }));
    } else if (msg.type === "answer" && role === "host" && pc) {
      await pc.setRemoteDescription(new RTCSessionDescription(msg.sdp));
    } else if (msg.type === "ice-candidate" && pc) {
      try {
        await pc.addIceCandidate(new RTCIceCandidate(msg.candidate));
      } catch {
        // Ignore stale candidates
      }
    } else if (msg.type === "peer_left") {
      remotePlaceholder.classList.remove("hidden");
      remotePlaceholder.textContent = "Peer left the call. Waiting for reconnect...";
    } else if (msg.type === "challenge_issued") {
      handleChallengeIssued(msg.challenge);
    } else if (msg.type === "challenge_result" && role === "host") {
      clearChallengeOverlay();
      appendFeedItem(msg.instruction, msg.passed ? "Pass" : `Fail (${msg.reason || "missed"})`, msg.passed);
    } else if (msg.type === "voice_sample_result") {
      const isHuman = msg.classification === "HUMAN";
      const pct = Math.round(msg.confidence * 100);
      voiceMonitorStatus.className = `verdict-cell ${isHuman ? "verdict-pass" : "verdict-fail"}`;
      voiceMonitorText.textContent = `${msg.classification} · ${pct}%`;
      appendFeedItem("Passive voice sample", `${msg.classification} · ${pct}%`, isHuman);
    }
  };
}

// Host challenge triggers
function sendChallengeTrigger(category = null, customPrompt = null) {
  if (ws?.readyState !== WebSocket.OPEN) return;
  ws.send(JSON.stringify({ type: "trigger_challenge", category, custom_prompt: customPrompt, ttl_seconds: 15 }));
}

if (sendRandomBtn) {
  sendRandomBtn.addEventListener("click", () => sendChallengeTrigger());
}

document.querySelectorAll(".btn-cat").forEach((btn) => {
  btn.addEventListener("click", () => sendChallengeTrigger(btn.dataset.cat));
});

if (customPromptForm) {
  customPromptForm.addEventListener("submit", (e) => {
    e.preventDefault();
    const text = customPromptInput.value.trim();
    if (!text) return;
    sendChallengeTrigger("speech", text);
    customPromptInput.value = "";
  });
}

function scheduleAutoChallenge() {
  if (autoTimer) clearTimeout(autoTimer);
  if (!autoRandomToggle?.checked) return;
  const delay = 18000 + Math.floor(Math.random() * 10000); // 18-28s random interval
  autoTimer = setTimeout(() => {
    if (autoRandomToggle?.checked && !activeChallenge) {
      sendChallengeTrigger();
    }
    scheduleAutoChallenge();
  }, delay);
}

if (autoRandomToggle) {
  autoRandomToggle.addEventListener("change", () => {
    if (autoRandomToggle.checked) scheduleAutoChallenge();
    else if (autoTimer) clearTimeout(autoTimer);
  });
}

function clearChallengeOverlay() {
  activeChallenge = null;
  if (challengeInterval) clearInterval(challengeInterval);
  if (guestRafId) cancelAnimationFrame(guestRafId);
  meetingChallengeOverlay.classList.add("hidden");
  if (role === "guest") {
    guestTaskBadge.textContent = "Standby";
    guestLiveMetric.textContent = "";
  }
}

async function handleChallengeIssued(ch) {
  clearChallengeOverlay();
  activeChallenge = ch;
  meetingChallengeOverlay.classList.remove("hidden");
  overlayTaskText.textContent = ch.instruction;

  const totalMs = (ch.ttl_seconds || 15) * 1000;
  const deadline = new Date(ch.expires_at).getTime();

  if (role === "guest") {
    guestTaskBadge.textContent = "Active";
    guestTaskInstruction.textContent = ch.instruction;
    startGuestChallengeVerifier(ch);
  }

  challengeInterval = setInterval(() => {
    const remainingMs = Math.max(0, deadline - Date.now());
    const secs = Math.ceil(remainingMs / 1000);
    overlayTaskTimer.textContent = `${secs}s`;
    overlayProgressFill.style.width = `${Math.round((remainingMs / totalMs) * 100)}%`;

    if (remainingMs <= 0) {
      if (role === "guest" && activeChallenge) {
        finishGuestChallenge(false, "Timed out");
      } else {
        clearChallengeOverlay();
      }
    }
  }, 200);
}

async function initGuestDetectors() {
  try {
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
      numFaces: 1,
    });
    handLandmarker = await HandLandmarker.createFromOptions(vision, {
      baseOptions: {
        modelAssetPath:
          "https://storage.googleapis.com/mediapipe-models/hand_landmarker/hand_landmarker/float16/1/hand_landmarker.task",
        delegate: "GPU",
      },
      runningMode: "VIDEO",
      numHands: 1,
    });
  } catch {
    // Fallback handled gracefully
  }
}

async function startGuestChallengeVerifier(ch) {
  if (ch.type === "turn_head") {
    guestDetector = new HeadTurnDetector(ch.params.direction);
  } else if (ch.type === "blink_twice") {
    guestDetector = new BlinkCounter();
  } else if (ch.type === "show_fingers") {
    guestDetector = new FingerCountDetector(ch.params.target_fingers, 350);
  } else {
    guestDetector = new LipActivityDetector(0.18, 10);
    await micRecorder.start(localStream);
  }

  const startedAt = performance.now();
  let lastTime = -1;

  const tick = async () => {
    if (!activeChallenge || activeChallenge.id !== ch.id) return;
    if (localVideo.currentTime !== lastTime) {
      lastTime = localVideo.currentTime;
      const now = performance.now();

      if (ch.type === "show_fingers" && handLandmarker) {
        const res = handLandmarker.detectForVideo(localVideo, now);
        const hand = res.landmarks?.[0];
        const count = hand ? countExtendedFingers(hand) : 0;
        guestLiveMetric.textContent = `Fingers detected: ${count} / ${ch.params.target_fingers}`;
        if (guestDetector.update(count, now)) {
          finishGuestChallenge(true);
          return;
        }
      } else if (faceLandmarker) {
        const res = faceLandmarker.detectForVideo(localVideo, now);
        const lm = res.faceLandmarks?.[0];
        if (lm) {
          if (ch.type === "turn_head") {
            const yaw = computeYawRatio(lm);
            guestLiveMetric.textContent = `Head yaw: ${yaw.toFixed(2)}`;
            if (guestDetector.update(yaw, now)) {
              finishGuestChallenge(true);
              return;
            }
          } else if (ch.type === "blink_twice") {
            const ear = computeEAR(lm);
            const blinks = guestDetector.update(ear);
            guestLiveMetric.textContent = `Blinks: ${Math.min(blinks, 2)} / 2`;
            if (blinks >= 2) {
              finishGuestChallenge(true);
              return;
            }
          } else {
            const mar = computeMAR(lm);
            const active = guestDetector.update(mar);
            if (active && now - startedAt >= 2400) {
              const { audioBase64 } = await micRecorder.stop();
              if (audioBase64) {
                fetch("/api/meeting/voice-sample", {
                  method: "POST",
                  headers: { "Content-Type": "application/json" },
                  body: JSON.stringify({ room_id: roomId, audio_base64: audioBase64 }),
                }).catch(() => {});
              }
              finishGuestChallenge(true);
              return;
            }
          }
        }
      }
    }
    guestRafId = requestAnimationFrame(tick);
  };

  guestRafId = requestAnimationFrame(tick);
}

async function finishGuestChallenge(passed, reason = null) {
  if (!activeChallenge) return;
  const ch = activeChallenge;
  await micRecorder.stop();
  clearChallengeOverlay();
  appendFeedItem(ch.instruction, passed ? "Pass" : `Fail (${reason || "missed"})`, passed);

  if (ws?.readyState === WebSocket.OPEN) {
    ws.send(
      JSON.stringify({
        type: "challenge_result",
        challenge_id: ch.id,
        challenge_type: ch.type,
        instruction: ch.instruction,
        passed,
        confidence: passed ? 0.92 : 0.0,
        reason,
      })
    );
  }
}

// Passive background voice sampler (random 14-22s intervals when Guest is speaking)
function startPassiveVoiceSampler() {
  const AudioCtx = window.AudioContext || window.webkitAudioContext;
  if (!AudioCtx || !localStream) return;

  passiveCtx = new AudioCtx();
  const source = passiveCtx.createMediaStreamSource(localStream);
  const processor = passiveCtx.createScriptProcessor(4096, 1, 1);

  let nextEligibleAt = performance.now() + 10000;
  let capturing = false;
  let captured = [];
  let capturedSamples = 0;
  const targetSamples = Math.round(passiveCtx.sampleRate * 1.6);

  processor.onaudioprocess = (event) => {
    const input = event.inputBuffer.getChannelData(0);
    if (!capturing) {
      if (performance.now() < nextEligibleAt || activeChallenge) return;
      let sumSq = 0;
      for (let i = 0; i < input.length; i += 1) sumSq += input[i] * input[i];
      const rms = Math.sqrt(sumSq / input.length);
      if (rms > 0.015) {
        capturing = true;
        captured = [new Float32Array(input)];
        capturedSamples = input.length;
      }
      return;
    }

    captured.push(new Float32Array(input));
    capturedSamples += input.length;
    if (capturedSamples >= targetSamples) {
      capturing = false;
      nextEligibleAt = performance.now() + 14000 + Math.random() * 8000;
      const merged = new Float32Array(capturedSamples);
      let off = 0;
      for (const c of captured) {
        merged.set(c, off);
        off += c.length;
      }
      const b64 = encodeWavBase64(merged, passiveCtx.sampleRate);
      fetch("/api/meeting/voice-sample", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ room_id: roomId, audio_base64: b64 }),
      }).catch(() => {});
    }
  };

  source.connect(processor);
  processor.connect(passiveCtx.destination);
}
