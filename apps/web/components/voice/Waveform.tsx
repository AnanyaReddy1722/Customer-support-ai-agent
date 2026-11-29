"use client";

import { useEffect, useRef } from "react";

/**
 * Live dual waveform: customer mic (indigo, upper) and agent voice (emerald, lower),
 * drawn from Web Audio AnalyserNodes at display refresh rate.
 */
export function Waveform({
  mic,
  out,
  active,
}: {
  mic?: AnalyserNode;
  out?: AnalyserNode;
  active: boolean;
}) {
  const canvas = useRef<HTMLCanvasElement>(null);

  useEffect(() => {
    const el = canvas.current;
    if (!el) return;
    const g = el.getContext("2d");
    if (!g) return;
    let raf = 0;
    const micBuf = new Uint8Array(mic?.frequencyBinCount ?? 128);
    const outBuf = new Uint8Array(out?.frequencyBinCount ?? 128);

    const draw = () => {
      const dpr = window.devicePixelRatio || 1;
      const w = el.clientWidth;
      const h = el.clientHeight;
      if (el.width !== w * dpr || el.height !== h * dpr) {
        el.width = w * dpr;
        el.height = h * dpr;
      }
      g.setTransform(dpr, 0, 0, dpr, 0, 0);
      g.clearRect(0, 0, w, h);

      mic?.getByteFrequencyData(micBuf);
      out?.getByteFrequencyData(outBuf);

      const bars = Math.floor(w / 5);
      const mid = h / 2;
      for (let i = 0; i < bars; i++) {
        // Mirror around the centre so speech energy appears in the middle.
        const pos = Math.abs(i - bars / 2) / (bars / 2);
        const bin = Math.floor(pos * 48) + 2;
        const m = mic && active ? micBuf[bin] / 255 : 0;
        const o = out && active ? outBuf[bin] / 255 : 0;
        const idle = active ? 0.04 : 0.02;
        const mh = Math.max(idle, m) * (mid - 2);
        const oh = Math.max(idle, o) * (mid - 2);
        const x = i * 5;
        g.fillStyle = "rgba(99, 102, 241, 0.9)";
        g.fillRect(x, mid - mh, 3, mh);
        g.fillStyle = "rgba(16, 185, 129, 0.9)";
        g.fillRect(x, mid, 3, oh);
      }
      raf = requestAnimationFrame(draw);
    };
    raf = requestAnimationFrame(draw);
    return () => cancelAnimationFrame(raf);
  }, [mic, out, active]);

  return <canvas ref={canvas} className="h-14 w-full" aria-hidden="true" />;
}
