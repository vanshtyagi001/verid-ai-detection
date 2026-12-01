/**
 * Hand landmark geometry & finger-counting detector for MediaPipe HandLandmarker.
 */

const FINGER_PAIRS = [
  [8, 6],   // Index: tip vs PIP
  [12, 10], // Middle: tip vs PIP
  [16, 14], // Ring: tip vs PIP
  [20, 18], // Pinky: tip vs PIP
];

/**
 * Count extended fingers (0-5) from a single MediaPipe 21-point hand landmark array.
 */
export function countExtendedFingers(landmarks) {
  if (!landmarks || landmarks.length < 21) return 0;
  let count = 0;

  // Vertical extension for index, middle, ring, pinky
  for (const [tipIdx, pipIdx] of FINGER_PAIRS) {
    if (landmarks[tipIdx].y < landmarks[pipIdx].y - 0.02) {
      count += 1;
    }
  }

  // Thumb extension: horizontal distance from thumb tip (4) to pinky MCP (17)
  // vs thumb IP (3) to pinky MCP (17) works regardless of left/right hand or mirroring
  const pinkyMcp = landmarks[17];
  const thumbTip = landmarks[4];
  const thumbIp = landmarks[3];
  const tipDist = Math.hypot(thumbTip.x - pinkyMcp.x, thumbTip.y - pinkyMcp.y);
  const ipDist = Math.hypot(thumbIp.x - pinkyMcp.x, thumbIp.y - pinkyMcp.y);
  if (tipDist > ipDist * 1.15) {
    count += 1;
  }

  return count;
}

/**
 * Requires holding the target finger count steady for holdMs milliseconds.
 */
export class FingerCountDetector {
  constructor(targetCount, holdMs = 350) {
    this.targetCount = targetCount;
    this.holdMs = holdMs;
    this.matchedAt = null;
    this.passed = false;
  }

  update(observedCount, nowMs = performance.now()) {
    if (this.passed) return true;
    if (observedCount === this.targetCount) {
      if (this.matchedAt === null) {
        this.matchedAt = nowMs;
      } else if (nowMs - this.matchedAt >= this.holdMs) {
        this.passed = true;
      }
    } else {
      this.matchedAt = null;
    }
    return this.passed;
  }
}
