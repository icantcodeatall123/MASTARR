import { useEffect } from "react";

/** Easter eggs and celebrations that live in the browser (Settings > Extras): the projector click and the bus the realtime events use to reach the celebrations. */

// -- the projector -----------------------------------------------------------------------------------------------------

let audio: AudioContext | null = null;

/** A projector's clatter, made up on the spot (no sound files): a second of a film running through the gate at
 * 24 frames a second, each frame a short tick of filtered noise. Quiet, and only after a click. */
export function playProjector(seconds = 1.1) {
  try {
    const Context = window.AudioContext ?? (window as unknown as { webkitAudioContext?: typeof AudioContext }).webkitAudioContext;
    if (!Context) return;
    audio = audio ?? new Context();
    const ctx = audio;
    const length = Math.floor(ctx.sampleRate * 0.012);
    const buffer = ctx.createBuffer(1, length, ctx.sampleRate);
    const data = buffer.getChannelData(0);
    for (let i = 0; i < length; i++) data[i] = (Math.random() * 2 - 1) * (1 - i / length) ** 3;
    const master = ctx.createGain();
    master.gain.value = 0.18;
    master.connect(ctx.destination);
    const start = ctx.currentTime + 0.02;
    const frames = Math.round(seconds * 24);
    for (let f = 0; f < frames; f++) {
      const source = ctx.createBufferSource();
      source.buffer = buffer;
      const filter = ctx.createBiquadFilter();
      filter.type = "bandpass";
      filter.frequency.value = f % 2 ? 2600 : 1800;
      filter.Q.value = 3;
      const gain = ctx.createGain();
      gain.gain.value = 0.6 + Math.random() * 0.4;
      source.connect(filter).connect(gain).connect(master);
      source.start(start + f / 24 + (Math.random() - 0.5) * 0.004);
    }
  } catch {
    // no sound is fine
  }
}

// -- the celebrations' bus ---------------------------------------------------------------------------------------------

export interface Achievement {
  key: string;
  kind: "milestone" | "badge";
  name: string;
  description: string;
  icon: string;
  /** How hard it is: easy, medium, hard, legendary, impossible. */
  tier: "easy" | "medium" | "hard" | "legendary" | "impossible";
  goal: number;
  unit: string;
  progress: number | null;
  unlocked_at: string | null;
  quiet: boolean;
}

export interface ImportedEvent {
  event_type: string;
  media_type: "movie" | "tv" | null;
  source_title: string;
  quality: { quality?: { name?: string; resolution?: number } } | null;
  movie_id: number | null;
  series_id: number | null;
  /** The library title's name: "Heat (1995)", a series' title and "S02E05". */
  movie_title?: string | null;
  series_title?: string | null;
  episode_label?: string | null;
  data: { upgrade?: boolean; previous_quality?: { quality?: { name?: string; resolution?: number } } | null };
}

type Celebration = { type: "achievement"; achievement: Achievement } | { type: "imported"; event: ImportedEvent };
const celebrationListeners = new Set<(c: Celebration) => void>();

export function celebrate(c: Celebration) {
  for (const listener of celebrationListeners) listener(c);
}

export function useCelebrations(listener: (c: Celebration) => void) {
  useEffect(() => {
    celebrationListeners.add(listener);
    return () => {
      celebrationListeners.delete(listener);
    };
  }, [listener]);
}
