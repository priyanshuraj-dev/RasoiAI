"use client";

import React, { useEffect, useRef } from "react";

interface Snowflake {
  x: number;
  y: number;
  r: number;
  s: number;
  d: number;
}

export function WinterKitchenBackdrop() {
  const canvasRef = useRef<HTMLCanvasElement | null>(null);

  useEffect(() => {
    if (typeof window === "undefined") return;
    if (window.matchMedia("(prefers-reduced-motion: reduce)").matches) return;

    const canvas = canvasRef.current;
    if (!canvas) return;
    const ctx = canvas.getContext("2d");
    if (!ctx) return;

    let w = (canvas.width = window.innerWidth);
    let h = (canvas.height = window.innerHeight);

    const onResize = () => {
      w = canvas.width = window.innerWidth;
      h = canvas.height = window.innerHeight;
    };
    window.addEventListener("resize", onResize);

    const count = Math.min(80, Math.floor(window.innerWidth / 16));
    const flakes: Snowflake[] = [];
    for (let i = 0; i < count; i++) {
      flakes.push({
        x: Math.random() * w,
        y: Math.random() * h,
        r: 1.4 + Math.random() * 3,
        s: 0.4 + Math.random() * 1.1,
        d: Math.random() * 6.28,
      });
    }

    let rafId = 0;
    const tick = () => {
      ctx.clearRect(0, 0, w, h);
      for (const p of flakes) {
        p.y += p.s;
        p.d += 0.012;
        p.x += Math.sin(p.d) * 0.5;
        if (p.y > h + 5) {
          p.y = -5;
          p.x = Math.random() * w;
        }
        ctx.beginPath();
        ctx.arc(p.x, p.y, p.r, 0, 6.28);
        ctx.fillStyle = "rgba(120,170,215,0.5)";
        ctx.fill();
        ctx.strokeStyle = "rgba(255,255,255,0.9)";
        ctx.stroke();
      }
      rafId = window.requestAnimationFrame(tick);
    };

    rafId = window.requestAnimationFrame(tick);

    return () => {
      window.removeEventListener("resize", onResize);
      window.cancelAnimationFrame(rafId);
    };
  }, []);

  return (
    <>
      <canvas
        ref={canvasRef}
        id="snow"
        aria-hidden="true"
        className="pointer-events-none fixed inset-0 z-30 h-full w-full"
      />
      <div className="frosted-window left-[14px]" aria-hidden="true" />
      <div className="frosted-window right-[14px]" aria-hidden="true" />
    </>
  );
}
