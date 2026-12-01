/**
 * High-precision facial landmark geometry, 3D head pose, blendshape blink physics,
 * and lip-audio temporal sync for MediaPipe FaceLandmarker.
 */

const LEFT_EYE = [33, 160, 158, 133, 153, 144];
const RIGHT_EYE = [362, 385, 387, 263, 373, 380];

function dist(a, b) {
  return Math.hypot(a.x - b.x, a.y - b.y);
}

function eyeAspectRatio(landmarks, indices) {
  const [p1, p2, p3, p4, p5, p6] = indices.map((idx) => landmarks[idx]);
  const horizontal = dist(p1, p4);
  if (horizontal < 1e-6) return 0;
  return (dist(p2, p6) + dist(p3, p5)) / (2 * horizontal);
}

/**
 * Average Eye Aspect Ratio across both eyes.
 */
export function computeEAR(landmarks) {
  return (eyeAspectRatio(landmarks, LEFT_EYE) + eyeAspectRatio(landmarks, RIGHT_EYE)) / 2;
}

/**
 * Normalized 2D nose-to-cheek horizontal position in [0, 1] (fallback).
 */
export function computeYawRatio(landmarks) {
  const nose = landmarks[1];
  const minX = Math.min(landmarks[234].x, landmarks[454].x);
  const maxX = Math.max(landmarks[234].x, landmarks[454].x);
  const span = maxX - minX;
  if (span < 1e-6) return 0.5;
  return (nose.x - minX) / span;
}

/**
 * Mouth Aspect Ratio (MAR) for detecting active lip movement.
 */
export function computeMAR(landmarks) {
  const width = dist(landmarks[78], landmarks[308]);
  if (width < 1e-6) return 0;
  return dist(landmarks[13], landmarks[14]) / width;
}

/**
 * Extract 3D Euler angles (yawDeg, pitchDeg, rollDeg) from MediaPipe 4x4 column-major matrix.
 * In selfie camera coordinates:
 * - Turning user's real-world LEFT yields positive yawDeg.
 * - Turning user's real-world RIGHT yields negative yawDeg.
 */
export function computeHeadPoseDegrees(matrixData) {
  if (!matrixData || matrixData.length < 16) return null;
  // Column-major 4x4: R00=m[0], R10=m[1], R20=m[2], R01=m[4], R11=m[5], R21=m[6], R02=m[8], R12=m[9], R22=m[10]
  const r20 = matrixData[2];
  const r21 = matrixData[6];
  const r22 = matrixData[10];
  const r00 = matrixData[0];
  const r10 = matrixData[1];

  const sy = Math.sqrt(r00 * r00 + r10 * r10);
  const radToDeg = 180 / Math.PI;
  const yawDeg = Math.atan2(-r20, sy) * radToDeg;
  const pitchDeg = Math.atan2(r21, r22) * radToDeg;
  const rollDeg = Math.atan2(r10, r00) * radToDeg;

  return { yawDeg, pitchDeg, rollDeg };
}

/**
 * Extract key ARKit blendshape scores from MediaPipe FaceLandmarker output.
 */
export function extractBlendshapeScores(faceBlendshapes) {
  const cats = faceBlendshapes?.categories;
  if (!cats || !cats.length) {
    return { eyeBlinkLeft: null, eyeBlinkRight: null, jawOpen: null };
  }
  const map = {};
  for (const c of cats) {
    map[c.categoryName] = c.score;
  }
  return {
    eyeBlinkLeft: map.eyeBlinkLeft ?? null,
    eyeBlinkRight: map.eyeBlinkRight ?? null,
    jawOpen: map.jawOpen ?? null,
  };
}

/**
 * Dual-signal blink counter (EAR + MediaPipe eyeBlink blendshapes) with duration bounds [70ms, 650ms].
 */
export class BlinkCounter {
  constructor(closeEar = 0.21, openEar = 0.24, minBlinkMs = 70, maxBlinkMs = 650) {
    this.closeEar = closeEar;
    this.openEar = openEar;
    this.minBlinkMs = minBlinkMs;
    this.maxBlinkMs = maxBlinkMs;
    this.state = "OPEN";
    this.closedAt = null;
    this.count = 0;
    this.durationsMs = [];
    this.minEar = 1.0;
  }

  update(ear, blendshapes = null, nowMs = performance.now()) {
    if (ear < this.minEar) this.minEar = ear;

    const hasBlend =
      blendshapes?.eyeBlinkLeft != null && blendshapes?.eyeBlinkRight != null;
    const avgBlink = hasBlend
      ? (blendshapes.eyeBlinkLeft + blendshapes.eyeBlinkRight) / 2
      : null;

    const isClosed = hasBlend ? avgBlink > 0.45 || ear < this.closeEar : ear < this.closeEar;
    const isOpen = hasBlend ? avgBlink < 0.24 && ear > this.openEar : ear > this.openEar;

    if (this.state === "OPEN" && isClosed) {
      this.state = "CLOSED";
      this.closedAt = nowMs;
    } else if (this.state === "CLOSED" && isOpen) {
      this.state = "OPEN";
      const dur = nowMs - (this.closedAt ?? nowMs);
      if (dur >= this.minBlinkMs && dur <= this.maxBlinkMs) {
        this.count += 1;
        this.durationsMs.push(Math.round(dur));
      }
      this.closedAt = null;
    }
    return this.count;
  }
}

/**
 * Sustained 3D head-turn detector (degrees) with 2D yawRatio fallback.
 */
export class HeadTurnDetector {
  constructor(direction, holdMs = 280, minYawDeg = 18) {
    this.direction = direction;
    this.holdMs = holdMs;
    this.minYawDeg = minYawDeg;
    this.enteredAt = null;
    this.passed = false;
    this.peakYawDeg = 0;
    this.maxRollDeg = 0;
    this.holdDurationMs = 0;
  }

  update(yawValue, pose = null, nowMs = performance.now()) {
    if (this.passed) return true;

    let isTurned = false;
    if (pose && Number.isFinite(pose.yawDeg)) {
      const absRoll = Math.abs(pose.rollDeg);
      if (absRoll > this.maxRollDeg) this.maxRollDeg = absRoll;
      if (this.direction === "left") {
        if (pose.yawDeg > this.peakYawDeg) this.peakYawDeg = pose.yawDeg;
        isTurned = pose.yawDeg >= this.minYawDeg && absRoll < 28;
      } else {
        if (pose.yawDeg < this.peakYawDeg) this.peakYawDeg = pose.yawDeg;
        isTurned = pose.yawDeg <= -this.minYawDeg && absRoll < 28;
      }
    } else {
      isTurned = this.direction === "left" ? yawValue > 0.64 : yawValue < 0.36;
    }

    if (isTurned) {
      if (this.enteredAt === null) {
        this.enteredAt = nowMs;
      } else {
        this.holdDurationMs = Math.round(nowMs - this.enteredAt);
        if (this.holdDurationMs >= this.holdMs) {
          this.passed = true;
        }
      }
    } else {
      this.enteredAt = null;
    }
    return this.passed;
  }
}

/**
 * Lip-activity detector for read_digits.
 */
export class LipActivityDetector {
  constructor(marThreshold = 0.20, requiredActiveFrames = 14) {
    this.marThreshold = marThreshold;
    this.requiredActiveFrames = requiredActiveFrames;
    this.activeFrames = 0;
  }

  update(mar, jawOpen = null) {
    const active = (jawOpen !== null && jawOpen > 0.16) || mar > this.marThreshold;
    if (active) {
      this.activeFrames += 1;
    }
    return this.activeFrames >= this.requiredActiveFrames;
  }
}

/**
 * Compute temporal co-activity score in [0, 1] between lip aperture and mic RMS energy.
 */
export function computeLipAudioSync(lipTimeline, rmsTimeline) {
  if (!lipTimeline?.length || !rmsTimeline?.length) return null;
  let activeOverlap = 0;
  let totalSpeechBuckets = 0;

  for (const audioPt of rmsTimeline) {
    if (audioPt.rms < 0.012) continue;
    totalSpeechBuckets += 1;
    // Find nearest lip sample within 160ms
    const near = lipTimeline.find((l) => Math.abs(l.t - audioPt.t) <= 160 && l.val > 0.14);
    if (near) activeOverlap += 1;
  }

  if (totalSpeechBuckets === 0) return 0.0;
  return Number(Math.min(1.0, activeOverlap / totalSpeechBuckets).toFixed(3));
}
