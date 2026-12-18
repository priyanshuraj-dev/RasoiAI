"use client";

import React, { useCallback, useEffect, useRef, useState } from "react";
import { SantaCharacterSvg } from "./WinterIcons";

const CHORDS: readonly [number, number, number][] = [
  [261.63, 329.63, 392],
  [220, 261.63, 329.63],
  [220, 261.63, 349.23],
  [196, 246.94, 293.66],
  [261.63, 329.63, 392],
  [196, 246.94, 329.63],
  [220, 261.63, 349.23],
  [196, 246.94, 293.66],
];

const MELODY: readonly (readonly [number, number, number][])[] = [
  [
    [659.25, 0, 2],
    [587.33, 2, 1],
  ],
  [
    [523.25, 0, 2],
    [659.25, 2, 1],
  ],
  [
    [698.46, 0, 2],
    [523.25, 2, 1],
  ],
  [[587.33, 0, 3]],
  [
    [783.99, 0, 2],
    [659.25, 2, 1],
  ],
  [
    [659.25, 0, 1],
    [587.33, 1, 1],
    [493.88, 2, 1],
  ],
  [
    [523.25, 0, 2],
    [440, 2, 1],
  ],
  [
    [392, 0, 2],
    [587.33, 2, 1],
  ],
];

const BEAT = 0.68;

export function WinterTuneButton() {
  const [supported, setSupported] = useState(true);
  const [isPlaying, setIsPlaying] = useState(false);

  const ctxRef = useRef<AudioContext | null>(null);
  const masterRef = useRef<GainNode | null>(null);
  const wetRef = useRef<GainNode | null>(null);
  const timerRef = useRef<number | null>(null);
  const nextTimeRef = useRef(0);
  const barRef = useRef(0);
  const playingRef = useRef(false);

  useEffect(() => {
    const AudioCtx =
      window.AudioContext ||
      (window as unknown as { webkitAudioContext?: typeof AudioContext }).webkitAudioContext;
    if (!AudioCtx) {
      setSupported(false);
    }
  }, []);

  const stopAudio = useCallback(() => {
    if (timerRef.current !== null) {
      window.clearInterval(timerRef.current);
      timerRef.current = null;
    }
    const ctx = ctxRef.current;
    const master = masterRef.current;
    if (ctx && master) {
      master.gain.cancelScheduledValues(ctx.currentTime);
      master.gain.linearRampToValueAtTime(0, ctx.currentTime + 0.8);
    }
    playingRef.current = false;
    setIsPlaying(false);
  }, []);

  const playNote = useCallback((freq: number, time: number, dur: number, vol: number) => {
    const ctx = ctxRef.current;
    const master = masterRef.current;
    const wet = wetRef.current;
    if (!ctx || !master || !wet) return;

    const partials: readonly [number, OscillatorType, number][] = [
      [freq, "sine", vol],
      [freq * 2, "triangle", vol * 0.3],
    ];
    for (const [f, type, v] of partials) {
      const osc = ctx.createOscillator();
      const gain = ctx.createGain();
      osc.type = type;
      osc.frequency.value = f;
      gain.gain.setValueAtTime(0, time);
      gain.gain.linearRampToValueAtTime(v, time + 0.01);
      gain.gain.exponentialRampToValueAtTime(0.0001, time + dur);
      osc.connect(gain);
      gain.connect(master);
      gain.connect(wet);
      osc.start(time);
      osc.stop(time + dur + 0.05);
    }
  }, []);

  const playBells = useCallback(
    (time: number) => {
      [3520, 4186, 5274].forEach((freq, i) => {
        playNote(freq, time + i * 0.07, 0.35, 0.025);
      });
    },
    [playNote]
  );

  const playBar = useCallback(
    (time: number) => {
      const barIndex = barRef.current % 8;
      const chord = CHORDS[barIndex];
      chord.forEach((f, i) => playNote(f, time + i * BEAT, BEAT * 2.4, 0.13));
      playNote(chord[0] / 2, time, BEAT * 3, 0.16);
      MELODY[barIndex].forEach((m) =>
        playNote(m[0], time + m[1] * BEAT, m[2] * BEAT * 1.6, 0.12)
      );
      if (barIndex % 2 === 0) {
        playBells(time);
      }
    },
    [playBells, playNote]
  );

  const setupContext = useCallback(() => {
    const AudioCtx =
      window.AudioContext ||
      (window as unknown as { webkitAudioContext?: typeof AudioContext }).webkitAudioContext;
    if (!AudioCtx) return;

    const ctx = new AudioCtx();
    const master = ctx.createGain();
    master.gain.value = 0;
    master.connect(ctx.destination);

    const delay = ctx.createDelay(1);
    const fb = ctx.createGain();
    const lp = ctx.createBiquadFilter();
    const wet = ctx.createGain();
    wet.gain.value = 0.35;
    delay.delayTime.value = 0.38;
    fb.gain.value = 0.38;
    lp.type = "lowpass";
    lp.frequency.value = 2600;
    wet.connect(delay);
    delay.connect(lp);
    lp.connect(fb);
    fb.connect(delay);
    lp.connect(master);

    const noiseBuffer = ctx.createBuffer(1, ctx.sampleRate * 3, ctx.sampleRate);
    const channel = noiseBuffer.getChannelData(0);
    for (let i = 0; i < channel.length; i++) {
      channel[i] = Math.random() * 2 - 1;
    }
    const source = ctx.createBufferSource();
    source.buffer = noiseBuffer;
    source.loop = true;

    const bp = ctx.createBiquadFilter();
    bp.type = "bandpass";
    bp.frequency.value = 420;
    bp.Q.value = 0.6;

    const windGain = ctx.createGain();
    windGain.gain.value = 0.05;

    const lfo = ctx.createOscillator();
    const lfoGain = ctx.createGain();
    lfo.frequency.value = 0.12;
    lfoGain.gain.value = 0.03;
    lfo.connect(lfoGain);
    lfoGain.connect(windGain.gain);
    lfo.start();

    source.connect(bp);
    bp.connect(windGain);
    windGain.connect(master);
    source.start();

    ctxRef.current = ctx;
    masterRef.current = master;
    wetRef.current = wet;
  }, []);

  const startAudio = useCallback(() => {
    if (!ctxRef.current) {
      setupContext();
    }
    const ctx = ctxRef.current;
    const master = masterRef.current;
    if (!ctx || !master) return;

    void ctx.resume();
    nextTimeRef.current = ctx.currentTime + 0.15;
    master.gain.cancelScheduledValues(ctx.currentTime);
    master.gain.linearRampToValueAtTime(0.55, ctx.currentTime + 1.5);

    timerRef.current = window.setInterval(() => {
      while (nextTimeRef.current < ctx.currentTime + 1.5) {
        playBar(nextTimeRef.current);
        nextTimeRef.current += 3 * BEAT;
        barRef.current += 1;
      }
    }, 300);

    playingRef.current = true;
    setIsPlaying(true);
  }, [playBar, setupContext]);

  useEffect(() => {
    const onVisibility = () => {
      if (document.hidden && playingRef.current) {
        stopAudio();
      }
    };
    document.addEventListener("visibilitychange", onVisibility);
    return () => {
      document.removeEventListener("visibilitychange", onVisibility);
      if (timerRef.current !== null) {
        window.clearInterval(timerRef.current);
      }
      if (ctxRef.current && ctxRef.current.state !== "closed") {
        void ctxRef.current.close();
      }
    };
  }, [stopAudio]);

  if (!supported) {
    return null;
  }

  return (
    <button
      type="button"
      onClick={() => (isPlaying ? stopAudio() : startAudio())}
      aria-pressed={isPlaying}
      aria-label="Play winter theme music"
      className="fixed bottom-[18px] left-[18px] z-40 inline-flex cursor-pointer items-center gap-2.5 rounded-full border-[3px] border-white bg-[#1f3a5f] py-1.5 pr-[18px] pl-2 text-[15px] font-semibold text-white shadow-[0_0_0_3px_#1f3a5f,0_8px_20px_rgba(31,58,95,0.25)]"
    >
      <span className="inline-flex h-8 w-8 items-center justify-center rounded-full bg-white p-0.5">
        <SantaCharacterSvg className="h-7 w-7" />
      </span>
      <span>{isPlaying ? "Pause winter tune" : "Play winter tune"}</span>
      <span
        className={`inline-flex h-4 items-end gap-[3px] ${isPlaying ? "tune-eq-active" : ""}`}
        aria-hidden="true"
      >
        <i className="block h-[5px] w-[3px] rounded-[2px] bg-[#f08a24]" />
        <i className="block h-[5px] w-[3px] rounded-[2px] bg-[#f08a24]" />
        <i className="block h-[5px] w-[3px] rounded-[2px] bg-[#f08a24]" />
      </span>
    </button>
  );
}
