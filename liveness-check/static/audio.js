/**
 * Browser PCM WAV microphone recorder + optional Web Speech API digit transcript.
 */

function writeAscii(view, offset, text) {
  for (let i = 0; i < text.length; i += 1) {
    view.setUint8(offset + i, text.charCodeAt(i));
  }
}

/**
 * Encode mono Float32Array PCM samples into a Base64 16-bit PCM WAV string.
 */
export function encodeWavBase64(samples, sampleRate) {
  const numSamples = samples.length;
  const buffer = new ArrayBuffer(44 + numSamples * 2);
  const view = new DataView(buffer);

  writeAscii(view, 0, "RIFF");
  view.setUint32(4, 36 + numSamples * 2, true);
  writeAscii(view, 8, "WAVE");
  writeAscii(view, 12, "fmt ");
  view.setUint32(16, 16, true); // PCM chunk size
  view.setUint16(20, 1, true); // PCM format
  view.setUint16(22, 1, true); // Mono
  view.setUint32(24, sampleRate, true);
  view.setUint32(28, sampleRate * 2, true); // Byte rate
  view.setUint16(32, 2, true); // Block align
  view.setUint16(34, 16, true); // Bits per sample
  writeAscii(view, 36, "data");
  view.setUint32(40, numSamples * 2, true);

  let offset = 44;
  for (let i = 0; i < numSamples; i += 1) {
    const clamped = Math.max(-1, Math.min(1, samples[i]));
    view.setInt16(offset, clamped < 0 ? clamped * 0x8000 : clamped * 0x7fff, true);
    offset += 2;
  }

  const bytes = new Uint8Array(buffer);
  let binary = "";
  const chunk = 0x8000;
  for (let i = 0; i < bytes.length; i += chunk) {
    binary += String.fromCharCode(...bytes.subarray(i, i + chunk));
  }
  return btoa(binary);
}

export class MicDigitRecorder {
  constructor({ onLevel, onTranscript } = {}) {
    this.onLevel = onLevel;
    this.onTranscript = onTranscript;
    this.audioCtx = null;
    this.source = null;
    this.processor = null;
    this.chunks = [];
    this.rmsTimeline = [];
    this.sampleRate = 16000;
    this.recognition = null;
    this.transcript = "";
    this.startedAt = 0;
    this.recording = false;
  }

  async start(mediaStream) {
    if (this.recording) return;
    const AudioCtx = window.AudioContext || window.webkitAudioContext;
    this.audioCtx = new AudioCtx();
    this.sampleRate = this.audioCtx.sampleRate;
    this.chunks = [];
    this.rmsTimeline = [];
    this.transcript = "";
    this.startedAt = performance.now();
    this.recording = true;

    this.source = this.audioCtx.createMediaStreamSource(mediaStream);
    this.processor = this.audioCtx.createScriptProcessor(4096, 1, 1);

    this.processor.onaudioprocess = (event) => {
      if (!this.recording) return;
      const input = event.inputBuffer.getChannelData(0);
      this.chunks.push(new Float32Array(input));
      let sumSq = 0;
      for (let i = 0; i < input.length; i += 1) {
        sumSq += input[i] * input[i];
      }
      const rms = Math.sqrt(sumSq / input.length);
      this.rmsTimeline.push({ t: Math.round(performance.now()), rms });
      if (this.onLevel) {
        this.onLevel(Math.min(1, rms * 6));
      }
    };

    this.source.connect(this.processor);
    this.processor.connect(this.audioCtx.destination);

    const SpeechRec = window.SpeechRecognition || window.webkitSpeechRecognition;
    if (SpeechRec) {
      this.recognition = new SpeechRec();
      this.recognition.lang = "en-US";
      this.recognition.continuous = true;
      this.recognition.interimResults = true;
      this.recognition.onresult = (event) => {
        let full = "";
        for (let i = 0; i < event.results.length; i += 1) {
          full += `${event.results[i][0].transcript} `;
        }
        this.transcript = full.trim();
        if (this.onTranscript) this.onTranscript(this.transcript);
      };
      this.recognition.onerror = () => {};
      try {
        this.recognition.start();
      } catch {
        // Ignore if already started
      }
    }
  }

  async stop() {
    if (!this.recording) {
      return { audioBase64: "", transcript: this.transcript, durationMs: 0 };
    }
    this.recording = false;
    const durationMs = Math.round(performance.now() - this.startedAt);

    if (this.recognition) {
      const rec = this.recognition;
      this.recognition = null;
      await new Promise((resolve) => {
        const timeout = setTimeout(resolve, 450);
        rec.onend = () => {
          clearTimeout(timeout);
          resolve();
        };
        try {
          rec.stop();
        } catch {
          clearTimeout(timeout);
          resolve();
        }
      });
    }

    if (this.processor) {
      this.processor.disconnect();
      this.processor = null;
    }
    if (this.source) {
      this.source.disconnect();
      this.source = null;
    }
    if (this.audioCtx) {
      await this.audioCtx.close();
      this.audioCtx = null;
    }
    if (this.onLevel) this.onLevel(0);

    const totalLen = this.chunks.reduce((acc, c) => acc + c.length, 0);
    const merged = new Float32Array(totalLen);
    let offset = 0;
    for (const chunk of this.chunks) {
      merged.set(chunk, offset);
      offset += chunk.length;
    }

    return {
      audioBase64: encodeWavBase64(merged, this.sampleRate),
      transcript: this.transcript,
      rmsTimeline: this.rmsTimeline,
      durationMs,
    };
  }
}
