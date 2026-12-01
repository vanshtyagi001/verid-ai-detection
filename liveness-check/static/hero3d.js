import * as THREE from "three";

const canvas = document.getElementById("hero3dCanvas");
const promptTextEl = document.getElementById("specimenPromptText");
const statusTagEl = document.getElementById("specimenStatusTag");

function randomDigits() {
  return Array.from({ length: 4 }, () => Math.floor(Math.random() * 10)).join(" ");
}

function createActionPool() {
  return [
    () => ({
      key: "turn_left",
      prompt: "Challenge: Turn head left",
      tag: "Yaw +0.74",
      targetYaw: 0.48,
      targetPitch: 0.0,
      blink: false,
      pulseVoice: false,
      fingers: 0,
    }),
    () => ({
      key: "turn_right",
      prompt: "Challenge: Turn head right",
      tag: "Yaw -0.71",
      targetYaw: -0.48,
      targetPitch: 0.0,
      blink: false,
      pulseVoice: false,
      fingers: 0,
    }),
    () => ({
      key: "look_up",
      prompt: "Challenge: Tilt head up",
      tag: "Pitch +0.32",
      targetYaw: 0.0,
      targetPitch: -0.26,
      blink: false,
      pulseVoice: false,
      fingers: 0,
    }),
    () => ({
      key: "blink_twice",
      prompt: "Challenge: Blink twice",
      tag: "2 / 2 confirmed",
      targetYaw: 0.04,
      targetPitch: 0.0,
      blink: true,
      pulseVoice: false,
      fingers: 0,
    }),
    () => {
      const count = 2 + Math.floor(Math.random() * 3); // 2, 3, or 4 fingers
      return {
        key: "show_fingers",
        prompt: `Challenge: Show ${count} fingers`,
        tag: `${count} fingers verified`,
        targetYaw: -0.1,
        targetPitch: 0.04,
        blink: false,
        pulseVoice: false,
        fingers: count,
      };
    },
    () => ({
      key: "read_digits",
      prompt: `Challenge: Read ${randomDigits()}`,
      tag: `Human · ${91 + Math.floor(Math.random() * 7)}%`,
      targetYaw: 0.0,
      targetPitch: 0.0,
      blink: false,
      pulseVoice: true,
      fingers: 0,
    }),
  ];
}

if (canvas) {
  initHero3D(canvas);
}

function initHero3D(targetCanvas) {
  let renderer;
  try {
    renderer = new THREE.WebGLRenderer({
      canvas: targetCanvas,
      antialias: true,
      alpha: true,
      powerPreference: "high-performance",
    });
  } catch {
    return;
  }

  const reducedMotion = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2));

  const scene = new THREE.Scene();
  const camera = new THREE.PerspectiveCamera(40, 1, 0.1, 50);
  camera.position.set(0, 0.1, 5.2);

  scene.add(new THREE.AmbientLight(0xffffff, 0.6));
  const keyLight = new THREE.DirectionalLight(0xeef4f6, 1.8);
  keyLight.position.set(3, 4, 4);
  scene.add(keyLight);

  const rimLight = new THREE.DirectionalLight(0x00d0ff, 1.1);
  rimLight.position.set(-4, -1, 2);
  scene.add(rimLight);

  // Root biometric head rig
  const rig = new THREE.Group();
  scene.add(rig);

  const headGeo = new THREE.IcosahedronGeometry(1.06, 2);
  const coreMat = new THREE.MeshStandardMaterial({
    color: 0x1d1f20,
    roughness: 0.45,
    metalness: 0.25,
    flatShading: true,
    transparent: true,
    opacity: 0.92,
  });
  const headCore = new THREE.Mesh(headGeo, coreMat);
  headCore.scale.set(0.92, 1.16, 0.96);
  rig.add(headCore);

  const wireGeo = new THREE.WireframeGeometry(headGeo);
  const wireMat = new THREE.LineBasicMaterial({
    color: 0x595e5e,
    transparent: true,
    opacity: 0.52,
  });
  const headWire = new THREE.LineSegments(wireGeo, wireMat);
  headWire.scale.set(0.935, 1.175, 0.975);
  rig.add(headWire);

  // Eye landmark nodes
  const eyeMat = new THREE.MeshBasicMaterial({ color: 0x5bf6bb });
  const eyeGeo = new THREE.SphereGeometry(0.042, 12, 12);
  const leftEye = new THREE.Mesh(eyeGeo, eyeMat);
  leftEye.position.set(-0.32, 0.16, 0.95);
  const rightEye = new THREE.Mesh(eyeGeo, eyeMat);
  rightEye.position.set(0.32, 0.16, 0.95);
  rig.add(leftEye, rightEye);

  // Mouth arc
  const mouthGeo = new THREE.TorusGeometry(0.16, 0.015, 8, 24, Math.PI);
  const mouthMat = new THREE.MeshBasicMaterial({ color: 0x00d0ff });
  const mouthArc = new THREE.Mesh(mouthGeo, mouthMat);
  mouthArc.position.set(0, -0.24, 0.95);
  mouthArc.rotation.z = Math.PI;
  rig.add(mouthArc);

  // Minimal geometric 3D hand rig (for "Show N fingers" action)
  const handGroup = new THREE.Group();
  handGroup.position.set(0.95, -0.62, 0.58);
  handGroup.scale.setScalar(0.001);
  scene.add(handGroup);

  const palmGeo = new THREE.BoxGeometry(0.42, 0.44, 0.12);
  const handMat = new THREE.MeshStandardMaterial({
    color: 0x2a2c2d,
    roughness: 0.4,
    metalness: 0.2,
  });
  const palm = new THREE.Mesh(palmGeo, handMat);
  handGroup.add(palm);

  const fingerGeo = new THREE.CapsuleGeometry(0.042, 0.28, 4, 8);
  const fingerTipMat = new THREE.MeshBasicMaterial({ color: 0x5bf6bb });
  const fingerMeshes = [];
  const fingerX = [-0.15, -0.05, 0.05, 0.15];
  for (let i = 0; i < 4; i += 1) {
    const f = new THREE.Mesh(fingerGeo, fingerTipMat);
    f.position.set(fingerX[i], 0.36, 0);
    handGroup.add(f);
    fingerMeshes.push(f);
  }

  // Acoustic voice pulse ring (hidden unless voice verification is active)
  const voiceRing = new THREE.Mesh(
    new THREE.TorusGeometry(1.36, 0.01, 8, 72),
    new THREE.MeshBasicMaterial({ color: 0x5bf6bb, transparent: true, opacity: 0.0 })
  );
  voiceRing.visible = false;
  scene.add(voiceRing);

  // Pointer tracking
  let pointerX = 0;
  let pointerY = 0;
  const parentEl = targetCanvas.parentElement;
  if (parentEl) {
    parentEl.addEventListener("pointermove", (e) => {
      const rect = parentEl.getBoundingClientRect();
      pointerX = ((e.clientX - rect.left) / rect.width - 0.5) * 2;
      pointerY = ((e.clientY - rect.top) / rect.height - 0.5) * 2;
    });
    parentEl.addEventListener("pointerleave", () => {
      pointerX = 0;
      pointerY = 0;
    });
  }

  const resize = () => {
    const rect = targetCanvas.getBoundingClientRect();
    if (rect.width === 0 || rect.height === 0) return;
    camera.aspect = rect.width / rect.height;
    camera.updateProjectionMatrix();
    renderer.setSize(rect.width, rect.height, false);
  };
  resize();
  const observer = new ResizeObserver(resize);
  observer.observe(targetCanvas);

  // Randomized non-repeating action scheduler with random intervals (2.6s - 4.8s)
  const pool = createActionPool();
  let currentAction = pool[0]();
  let actionStartedAt = 0;
  let timeoutId = null;

  const applyAction = (action) => {
    currentAction = action;
    actionStartedAt = elapsed;
    if (promptTextEl) promptTextEl.textContent = action.prompt;
    if (statusTagEl) statusTagEl.textContent = action.tag;
  };

  const scheduleNext = () => {
    const delayMs = 2600 + Math.floor(Math.random() * 2200);
    timeoutId = setTimeout(() => {
      const candidates = pool.filter((fn) => fn().key !== currentAction.key);
      const nextFn = candidates[Math.floor(Math.random() * candidates.length)];
      applyAction(nextFn());
      scheduleNext();
    }, delayMs);
  };

  const timer = new THREE.Timer();
  timer.connect(document);

  let elapsed = 0;
  applyAction(currentAction);
  if (!reducedMotion) {
    scheduleNext();
  }

  function animate() {
    timer.update();
    const dt = timer.getDelta();
    elapsed += dt;
    const actionAge = elapsed - actionStartedAt;

    const targetRotY =
      currentAction.targetYaw + pointerX * 0.32 + Math.sin(elapsed * 0.75) * 0.06;
    const targetRotX =
      currentAction.targetPitch + pointerY * 0.18 + Math.sin(elapsed * 0.6) * 0.03;

    rig.rotation.y += (targetRotY - rig.rotation.y) * Math.min(1, dt * 4.5);
    rig.rotation.x += (targetRotX - rig.rotation.x) * Math.min(1, dt * 4.5);
    rig.position.y = Math.sin(elapsed * 1.4) * 0.045;

    // Distinct double-blink envelope during blink_twice
    let eyeScaleY = 1.0;
    if (currentAction.blink) {
      const blink1 = Math.exp(-Math.pow((actionAge - 0.55) * 9, 2));
      const blink2 = Math.exp(-Math.pow((actionAge - 1.15) * 9, 2));
      eyeScaleY = Math.max(0.12, 1.0 - Math.max(blink1, blink2) * 0.88);
    }
    leftEye.scale.y = eyeScaleY;
    rightEye.scale.y = eyeScaleY;

    // Voice waveform + mouth modulation (ring visible ONLY during read_digits)
    if (currentAction.pulseVoice) {
      voiceRing.visible = true;
      const pulse = 1.0 + Math.sin(elapsed * 8.0) * 0.06;
      voiceRing.scale.set(pulse, pulse, 1);
      voiceRing.material.opacity += (0.45 - voiceRing.material.opacity) * Math.min(1, dt * 8);
      mouthArc.scale.y = 1.0 + Math.abs(Math.sin(elapsed * 10.0)) * 0.55;
    } else {
      voiceRing.material.opacity += (0.0 - voiceRing.material.opacity) * Math.min(1, dt * 8);
      if (voiceRing.material.opacity < 0.02) voiceRing.visible = false;
      mouthArc.scale.y += (1.0 - mouthArc.scale.y) * Math.min(1, dt * 8);
    }

    // Smooth 3D hand reveal & finger count during show_fingers
    const targetHandScale = currentAction.fingers > 0 ? 0.95 : 0.001;
    const nextHandScale =
      handGroup.scale.x + (targetHandScale - handGroup.scale.x) * Math.min(1, dt * 7);
    handGroup.scale.setScalar(nextHandScale);
    handGroup.rotation.z = Math.sin(elapsed * 2.0) * 0.06;
    for (let i = 0; i < fingerMeshes.length; i += 1) {
      const raised = i < currentAction.fingers;
      const targetY = raised ? 0.36 : 0.14;
      const targetScaleY = raised ? 1.0 : 0.35;
      fingerMeshes[i].position.y += (targetY - fingerMeshes[i].position.y) * Math.min(1, dt * 8);
      fingerMeshes[i].scale.y += (targetScaleY - fingerMeshes[i].scale.y) * Math.min(1, dt * 8);
    }

    renderer.render(scene, camera);
  }

  if (reducedMotion) {
    renderer.render(scene, camera);
  } else {
    renderer.setAnimationLoop(animate);
  }

  window.addEventListener("beforeunload", () => {
    if (timeoutId) clearTimeout(timeoutId);
    observer.disconnect();
    renderer.setAnimationLoop(null);
    headGeo.dispose();
    wireGeo.dispose();
    eyeGeo.dispose();
    mouthGeo.dispose();
    palmGeo.dispose();
    fingerGeo.dispose();
    coreMat.dispose();
    wireMat.dispose();
    eyeMat.dispose();
    mouthMat.dispose();
    handMat.dispose();
    fingerTipMat.dispose();
    renderer.dispose();
  });
}
