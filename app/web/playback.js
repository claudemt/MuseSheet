import {request} from "./api.js";

const decoder = new TextDecoder();
const LOOKAHEAD = 0.15;
const SAMPLE_ROOTS = [36, 48, 60, 72, 84, 96];

function sampleRoot(pitch) {
  return SAMPLE_ROOTS.reduce((closest, note) => Math.abs(note - pitch) < Math.abs(closest - pitch) ? note : closest);
}

function upperBound(items, value, key) {
  let low = 0;
  let high = items.length;
  while (low < high) {
    const mid = (low + high) >>> 1;
    if (key(items[mid]) <= value) low = mid + 1;
    else high = mid;
  }
  return low;
}

function readMidi(bytes) {
  const view = new DataView(bytes.buffer, bytes.byteOffset, bytes.byteLength);
  let cursor = 0;
  let limit = bytes.length;
  const require = (size) => {
    if (cursor + size > limit) throw new Error("MIDI 数据不完整。");
  };
  const byte = () => {
    require(1);
    return bytes[cursor++];
  };
  const uint16 = () => {
    require(2);
    const value = view.getUint16(cursor);
    cursor += 2;
    return value;
  };
  const uint32 = () => {
    require(4);
    const value = view.getUint32(cursor);
    cursor += 4;
    return value;
  };
  const take = (size) => {
    require(size);
    const data = bytes.subarray(cursor, cursor + size);
    cursor += size;
    return data;
  };
  const text = (size) => decoder.decode(take(size));
  const variable = () => {
    let value = 0;
    for (let index = 0; index < 4; index++) {
      const next = byte();
      value = (value << 7) | (next & 127);
      if (!(next & 128)) return value;
    }
    throw new Error("无效的 MIDI 时间编码。");
  };

  if (text(4) !== "MThd") throw new Error("无效的 MIDI 文件。");
  const headerSize = uint32();
  if (headerSize < 6) throw new Error("无效的 MIDI 文件头。");
  const format = uint16();
  const trackCount = uint16();
  const ppq = uint16();
  if (format > 1 || !ppq || ppq & 0x8000) throw new Error("此 MIDI 时间格式无法试听。");
  take(headerSize - 6);

  const tempos = [];
  const tracks = [];
  for (let id = 0; id < trackCount; id++) {
    limit = bytes.length;
    if (text(4) !== "MTrk") throw new Error("无效的 MIDI 音轨。");
    const trackSize = uint32();
    require(trackSize);
    limit = cursor + trackSize;

    const track = { id, name: "", notes: [], bends: new Map() };
    let tick = 0;
    let running = 0;
    const channels = new Map();
    const finish = (note, end, damped) => {
      if (end <= note.startTick) return;
      track.notes.push({ ...note, endTick: end, damped, track: id });
    };

    while (cursor < limit) {
      tick += variable();
      let status = byte();
      if (status < 128) {
        if (!running) throw new Error("无效的 MIDI 音轨状态。");
        cursor--;
        status = running;
      }
      if (status === 0xff) {
        running = 0;
        const kind = byte();
        const size = variable();
        const data = take(size);
        if (kind === 0x03) track.name = decoder.decode(data);
        if (kind === 0x51 && size === 3) {
          const micros = (data[0] << 16) | (data[1] << 8) | data[2];
          if (micros) tempos.push({ tick, micros });
        }
        if (kind === 0x2f) break;
        continue;
      }
      if (status === 0xf0 || status === 0xf7) {
        running = 0;
        take(variable());
        continue;
      }
      if (status >= 0xf0) throw new Error("不支持的 MIDI 系统消息。");

      running = status;
      const channel = status & 15;
      const event = status >> 4;
      const first = byte();
      const second = event === 0xc || event === 0xd ? 0 : byte();
      if (!channels.has(channel)) {
        channels.set(channel, {
          held: new Map(), pedal: false, sustained: [],
          dataEntry: 2, rpnLow: 127, rpnHigh: 127,
        });
      }
      const state = channels.get(channel);

      if (event === 0xc) {
        state.program = first;
      } else if (event === 0x9 && second > 0) {
        if (!state.held.has(first)) state.held.set(first, []);
        state.held.get(first).push({ pitch: first, velocity: second, channel, startTick: tick, program: state.program });
      } else if (event === 0x8 || event === 0x9) {
        const note = state.held.get(first)?.shift();
        if (!note) continue;
        if (state.pedal) state.sustained.push(note);
        else finish(note, tick, true);
      } else if (event === 0xb) {
        if (first === 64) {
          state.pedal = second >= 64;
          if (!state.pedal) {
            for (const note of state.sustained) finish(note, tick, false);
            state.sustained = [];
          }
        } else if (first === 101) {
          state.rpnHigh = second;
        } else if (first === 100) {
          state.rpnLow = second;
        } else if (first === 6 && !state.rpnHigh && !state.rpnLow) {
          state.dataEntry = second;
        }
      } else if (event === 0xe) {
        if (!track.bends.has(channel)) track.bends.set(channel, []);
        const value = (((second << 7) | first) - 8192) * state.dataEntry / 8192;
        track.bends.get(channel).push({ tick, value });
      }
    }

    for (const state of channels.values()) {
      for (const pending of state.held.values()) {
        for (const note of pending) finish(note, tick, true);
      }
      for (const note of state.sustained) finish(note, tick, false);
    }
    if (track.notes.length) tracks.push(track);
    cursor = limit;
  }
  return { tracks, tempos, ppq };
}

function tempoClock(tempos, ppq) {
  const changes = [{ tick: 0, micros: 500000, seconds: 0 }];
  for (const change of tempos.sort((left, right) => left.tick - right.tick)) {
    const previous = changes.at(-1);
    const seconds = previous.seconds + (change.tick - previous.tick) * previous.micros / (ppq * 1e6);
    if (change.tick === previous.tick) changes.pop();
    changes.push({ ...change, seconds });
  }
  return {
    toSeconds(tick) {
      const c = changes[Math.max(0, upperBound(changes, tick, (change) => change.tick) - 1)];
      return c.seconds + (tick - c.tick) * c.micros / (ppq * 1e6);
    },
    toTick(seconds) {
      const c = changes[Math.max(0, upperBound(changes, seconds, (change) => change.seconds) - 1)];
      return c.tick + (seconds - c.seconds) * ppq * 1e6 / c.micros;
    },
  };
}

const sectionTrim = { soprano: 0, alto: .25, tenor: .5, baritone: .9, bass: 1.25 };
const accompanimentTrim = { piano: -3.5, instrument: -2 };

function previewTrackGain(notes, role, sectionGains = {}) {
  let duration = 0;
  let energy = 0;
  for (const note of notes) {
    const weight = Math.min(2.5, Math.max(0, note.end - note.start));
    duration += weight;
    energy += weight * (note.velocity / 127) ** 3;
  }
  const mean = duration ? energy / duration : 0;
  const reference = (79 / 127) ** 3;
  const balance = mean ? Math.max(-3.5, Math.min(3.5, 10 * Math.log10(reference / mean))) : 0;
  const trim = accompanimentTrim[role] ?? Number(sectionGains[role] ?? sectionTrim[role] ?? 0);
  return 10 ** ((balance + trim) / 20);
}

export function parsePreview(preview) {
  if (!preview?.midi || !Array.isArray(preview.bars)) throw new Error("缺少试听事件。");
  const bytes = Uint8Array.from(atob(preview.midi), (value) => value.charCodeAt(0));
  const { tracks, tempos, ppq } = readMidi(bytes);
  const clock = tempoClock(tempos, ppq);
  const occurrences = new Map();
  const bars = preview.bars.filter((bar) => Number.isInteger(bar.measure) && bar.endTick > bar.tick)
    .map((bar) => {
      const occurrence = (occurrences.get(bar.measure) ?? 0) + 1;
      occurrences.set(bar.measure, occurrence);
      return { ...bar, occurrence };
    });
  const notes = tracks.flatMap((track) => {
    const played = track.notes.map((note) => ({
      ...note,
      start: clock.toSeconds(note.startTick),
      end: clock.toSeconds(note.endTick),
      bends: track.bends.get(note.channel) ?? [],
    }));
    const role = preview.trackRoles?.[track.id];
    const gain = previewTrackGain(played, role, preview.sectionGains);
    const laneIds = preview.trackLanes?.[track.id] ?? [];
    return played.map((note) => ({...note, gain, laneIds, voice: Object.hasOwn(sectionTrim, role)}));
  });
  notes.sort((left, right) => left.start - right.start);
  return { tracks, bars, notes, clock };
}

export function createPlayer({ onCursor = () => {}, onState = () => {}, onError = () => {} } = {}) {
  let context;
  let output;
  let timer;
  let frame;
  let transport;
  let playbackGeneration = 0;
  const active = new Map();
  const parsed = new WeakMap();
  const voices = new Map();
  const buffers = new Map();
  const requests = new Map();
  const buses = new Map();

  function trackBus(trackId) {
    if (!buses.has(trackId)) {
      const gain = context.createGain();
      gain.gain.value = 1;
      gain.connect(output);
      buses.set(trackId, gain);
    }
    return buses.get(trackId);
  }

  function setGain(trackId, linear) {
    if (!context) return;
    const bus = trackBus(trackId);
    const value = Number.isFinite(linear) && linear >= 0 ? linear : 1;
    bus.gain.setTargetAtTime(value, context.currentTime, 0.015);
  }

  function loadSample(program, pitch) {
    const root = sampleRoot(pitch);
    const key = `${program}/${root}`;
    if (!requests.has(key)) {
      const loading = request(`/api/sample/${key}`).then(async (response) => {
        buffers.set(key, await context.decodeAudioData(await response.arrayBuffer()));
      }).catch((error) => { requests.delete(key); throw error; });
      requests.set(key, loading);
    }
    return requests.get(key);
  }

  function getPreview(preview) {
    if (!parsed.has(preview)) parsed.set(preview, parsePreview(preview));
    return parsed.get(preview);
  }

  function ensureContext() {
    if (!context) {
      const Audio = globalThis.AudioContext || globalThis.webkitAudioContext;
      if (!Audio) throw new Error("此浏览器不支持内置试听。");
      context = new Audio();
      output = context.createDynamicsCompressor();
      output.threshold.value = -15;
      output.ratio.value = 4;
      output.connect(context.destination);
    }
    return context;
  }

  async function activate() {
    ensureContext();
    if (context.state === "suspended") await context.resume();
  }

  function preload(preview) {
    try {
      ensureContext();
      const data = getPreview(preview);
      const programs = new Set(preview.samplePrograms || []);
      const wanted = new Map();
      for (const note of data.notes) {
        if (note.channel === 9 || !programs.has(note.program)) continue;
        const key = `${note.program}/${sampleRoot(note.pitch)}`;
        if (!wanted.has(key)) wanted.set(key, [note.program, note.pitch]);
      }
      for (const [program, pitch] of wanted.values()) loadSample(program, pitch).catch(() => {});
    } catch {

    }
  }

  function quiet() {
    for (const [oscillator, gain] of active) {
      const now = context.currentTime;
      gain.gain.cancelScheduledValues(now);
      gain.gain.setTargetAtTime(0, now, 0.012);
      try { oscillator.stop(now + 0.045); } catch {  }
    }
    active.clear();
  }

  function clear() {
    clearInterval(timer);
    if (frame) cancelAnimationFrame(frame);
    quiet();
    transport = undefined;
  }

  function wave(track) {
    if (!voices.has(track)) {
      const harmonics = track % 4;
      const levels = new Float32Array([0, 1, 0.26 + harmonics * 0.075, 0.15, 0.055, 0.022]);
      const phases = new Float32Array(levels.length);
      voices.set(track, context.createPeriodicWave(phases, levels));
    }
    return voices.get(track);
  }

  function sound(note, when, end, scoreStart, scoreEnd, clock, speed, destination) {
    if (note.pitch < 0 || note.pitch > 127 || end <= when) return;
    const root = sampleRoot(note.pitch);
    const buffer = note.sample ? buffers.get(`${note.program}/${root}`) : null;
    const gain = context.createGain();
    const percussion = note.channel === 9;
    const source = buffer ? context.createBufferSource() : context.createOscillator();
    if (buffer) {
      source.buffer = buffer;
      source.playbackRate.value = 2 ** ((note.pitch - root) / 12);
      if (end - when > 1.4 && ![6, 24, 46, 47].includes(note.program)) {
        source.loop = true;
        source.loopStart = 0.45;
        source.loopEnd = 1.35;
      }
    } else {
      if (percussion) source.type = "triangle";
      else source.setPeriodicWave(wave(note.track));
      source.frequency.value = percussion ? 240 + note.pitch * 3 : 440 * 2 ** ((note.pitch - 69) / 12);
    }
    const amount = (buffer ? 0.72 : 0.085) * (note.velocity / 127) ** 1.5 * (note.gain ?? 1);
    const attack = Math.min(note.voice ? 0.009 : 0.014, (end - when) / 3);
    const release = percussion ? 0.033 : note.damped ? 0.058 : note.voice ? 0.075 : 0.11;
    const finish = percussion ? Math.min(end, when + 0.095) : end;
    gain.gain.setValueAtTime(0, when);
    gain.gain.linearRampToValueAtTime(amount, when + attack);
    if (!buffer) gain.gain.setTargetAtTime(amount * (note.voice ? 0.7 : 0.34), when + attack, percussion ? 0.012 : 0.16);
    gain.gain.setTargetAtTime(0, finish, release / 4);

    if (clock && note.bends?.length && !percussion) {
      let index = upperBound(note.bends, clock.toTick(scoreStart), (bend) => bend.tick);
      source.detune.setValueAtTime((note.bends[index - 1]?.value ?? 0) * 100, when);
      for (; index < note.bends.length; index++) {
        const bend = note.bends[index];
        const at = clock.toSeconds(bend.tick);
        if (at >= scoreEnd) break;
        source.detune.setValueAtTime(bend.value * 100, when + (at - scoreStart) / speed);
      }
    }
    source.connect(gain);
    gain.connect(destination ?? output);
    active.set(source, gain);
    source.onended = () => {
      active.delete(source);
      source.disconnect();
      gain.disconnect();
    };
    source.start(when);
    source.stop(finish + release);
  }

  function cursorAt(data, seconds) {
    const tick = data.clock.toTick(Math.max(0, seconds));
    const index = upperBound(data.bars, tick, (bar) => bar.tick) - 1;
    const bar = data.bars[Math.max(0, index)];
    if (!bar) return { measure: 0, tick, seconds, occurrence: 1 };
    return { measure: bar.measure, tick, seconds, occurrence: bar.occurrence };
  }

  function activePosition(state) {
    const elapsed = Math.max(0, context.currentTime - state.time) * state.speed;
    const firstLength = state.end - state.start;
    if (!state.loop || elapsed < firstLength) return state.start + Math.min(firstLength, elapsed);
    return state.lower + (elapsed - firstLength) % (state.end - state.lower);
  }

  function schedule(state) {
    const horizon = context.currentTime + LOOKAHEAD;
    for (;;) {
      const start = state.cycle ? state.lower : state.start;
      const cycleLength = (state.end - start) / state.speed;
      const origin = state.cycle
        ? state.time + (state.end - state.start) / state.speed + cycleLength * (state.cycle - 1)
        : state.time;
      if (cycleLength <= 0) return;
      if (origin >= horizon) return;
      while (state.next < state.notes.length) {
        const note = state.notes[state.next];
        const scoreStart = Math.max(note.start, start);
        const scoreEnd = Math.min(note.end, state.end);
        const when = origin + (scoreStart - start) / state.speed;
        if (when >= horizon) return;
        const end = origin + (scoreEnd - start) / state.speed;
        if (end > context.currentTime) {
          const actualStart = Math.max(context.currentTime, when);
          const adjustedStart = scoreStart + (actualStart - when) * state.speed;
          sound(note, actualStart, end, adjustedStart, scoreEnd, state.data.clock, state.speed, trackBus(note.track));
        }
        state.next++;
      }
      if (!state.loop || origin + cycleLength >= horizon) return;
      state.next = 0;
      state.cycle++;
    }
  }

  function stop() {
    playbackGeneration++;
    clear();
    onState("stopped");
  }

  function pause() {
    playbackGeneration++;
    if (!transport) return;
    const position = activePosition(transport);
    const cursor = cursorAt(transport.data, position);
    clear();
    onCursor(cursor);
    onState("paused");
  }

  async function play(preview, options = {}) {
    const generation = ++playbackGeneration;
    try {
      await activate();
      if (generation !== playbackGeneration) return false;
      clear();
      const data = getPreview(preview);
      const lower = data.bars.find((bar) => bar.measure === options.startMeasure) ?? data.bars[0];
      const upper = options.endMeasure === undefined ? undefined : data.bars.find(
        (bar) => bar.tick >= (lower?.tick ?? 0) && bar.measure === options.endMeasure,
      );
      const selected = options.tracks === undefined ? null : new Set(options.tracks);
      const last = data.notes.reduce((value, note) => Math.max(value, note.end), 0);
      const end = upper ? data.clock.toSeconds(upper.endTick) :
        Math.max(data.clock.toSeconds(data.bars.at(-1)?.endTick ?? 0), last);
      const requested = options.startTick ?? lower?.tick ?? 0;
      const lowerSeconds = data.clock.toSeconds(lower?.tick ?? 0);
      const start = Math.max(lowerSeconds, data.clock.toSeconds(requested));
      if (end <= start) {
        onState("stopped");
        return false;
      }
      const gains = options.gains ?? {};
      for (const [id, bus] of buses) {
        const value = Number.isFinite(gains[id]) && gains[id] >= 0 ? gains[id] : 1;
        bus.gain.value = value;
      }
      const state = {
        preview, data, start, end, lower: lowerSeconds,
        speed: 1,
        loop: Boolean(options.loop), next: 0, cycle: 0,
        notes: data.notes.filter((note) => note.end > lowerSeconds && note.start < end &&
          (!selected || selected.has(note.track))),
      };
      const programs = new Set(preview.samplePrograms || []);
      state.notes = state.notes.map((note) => {
        if (note.channel === 9 || !programs.has(note.program)) return note;
        loadSample(note.program, note.pitch).catch(() => {});
        return {...note, sample: true};
      });
      state.time = context.currentTime + 0.035;
      transport = state;
      onState("playing");
      timer = setInterval(() => schedule(state), 25);
      schedule(state);
      const update = () => {
        if (transport !== state) return;
        const position = activePosition(state);
        onCursor(cursorAt(data, position));
        if (!state.loop && position >= state.end) {
          stop();
          return;
        }
        frame = requestAnimationFrame(update);
      };
      frame = requestAnimationFrame(update);
      return true;
    } catch (error) {
      stop();
      onError(error);
      return false;
    }
  }

  async function audition(midi, { velocity = 82, duration = 0.28, program } = {}) {
    const inputs = Array.isArray(midi) || midi instanceof Set ? [...midi] : [midi];
    const pitches = [...new Set(inputs.filter((pitch) => Number.isInteger(pitch) && pitch >= 0 && pitch <= 127))];
    if (!pitches.length) return;
    try {
      await activate();
      const sample = Number.isInteger(program) && program > 0;
      for (const pitch of pitches) {
        const root = sampleRoot(pitch);
        if (sample && !buffers.has(`${program}/${root}`)) loadSample(program, pitch).catch(() => {});
      }
      const now = context.currentTime + 0.01;
      for (const pitch of pitches) {
        sound({ pitch, velocity, channel: 0, track: 0, program, sample }, now, now + duration);
      }
    } catch (error) {
      onError(error);
    }
  }

  return {
    activate, preload, play, pause, stop, audition, setGain,
    listTracks: (preview) => getPreview(preview).tracks.map(
      ({ id, name }) => ({ id, name: name || "音轨 " + id, lanes: preview.trackLanes?.[id] ?? [] }),
    ),
  };
}
