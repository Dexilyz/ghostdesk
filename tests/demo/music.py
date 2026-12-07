"""Original background music for the demo, made from scratch with numpy (no samples, no rights
issues): warm pads, a soft electric-piano arpeggio, a round bass, a gentle beat that enters with
the main part, a little melody on top, all through a long reverb. Quiet intro under the title,
full groove in the middle, one last chord that rings out under the end card.
    make(total_s, intro_s, outro_s, path) -> writes a 48 kHz stereo 16-bit WAV."""
import wave

import numpy as np

SR = 48000
BPM = 86
BEAT = 60 / BPM
BAR = 4 * BEAT
rng = np.random.default_rng(7)

# Fmaj9 - Am7 - Dm9 - Bbmaj7(#11)  ->  warm, hopeful, never resolves too hard
CHORDS = [[53, 57, 60, 64, 67], [57, 60, 64, 67, 72], [50, 57, 60, 64, 65], [46, 53, 57, 62, 64]]
ROOTS = [41, 45, 38, 34]
LAST = [41, 48, 57, 60, 64, 67, 72]          # Fmaj9 spread wide for the ending


def hz(n):
    return 440.0 * 2 ** ((n - 69) / 12)


def tvec(dur):
    return np.arange(int(dur * SR)) / SR


def lowpass(x, cutoff):
    a = np.exp(-2 * np.pi * cutoff / SR)
    y = np.empty_like(x)
    acc = 0.0
    # vectorised one-pole via lfilter-like recursion in blocks
    for i in range(0, len(x), 4096):
        blk = x[i:i + 4096]
        out = np.empty_like(blk)
        for j, v in enumerate(blk):
            acc = (1 - a) * v + a * acc
            out[j] = acc
        y[i:i + 4096] = out
    return y


def pad(note, dur):
    t = tvec(dur)
    f = hz(note)
    s = np.zeros_like(t)
    for det, ph, amp in ((0.0, 0.0, 1.0), (0.0035, 1.3, 0.8), (-0.003, 2.1, 0.8), (0.0, 0.7, 0.25)):
        mult = 2.0 if amp == 0.25 else 1.0
        s += amp * np.sin(2 * np.pi * f * mult * (1 + det) * t + ph + 0.6 * np.sin(2 * np.pi * 0.17 * t))
    env = np.minimum(1, t / 1.6) * np.minimum(1, np.maximum(0, (dur - t) / 1.8))
    return s / 2.85 * env


def epiano(note, dur=2.6, vel=1.0):
    t = tvec(dur)
    f = hz(note)
    s = (np.sin(2 * np.pi * f * t) * np.exp(-t * 1.8)
         + 0.42 * np.sin(2 * np.pi * 2 * f * t) * np.exp(-t * 3.5)
         + 0.12 * np.sin(2 * np.pi * 3.01 * f * t) * np.exp(-t * 6)
         + 0.05 * np.sin(2 * np.pi * 7.0 * f * t) * np.exp(-t * 18))
    s *= (1 - np.exp(-t * 300)) * (1 + 0.04 * np.sin(2 * np.pi * 4.5 * t))
    return s * vel / 1.6


def bass(note, dur):
    t = tvec(dur)
    f = hz(note)
    s = np.sin(2 * np.pi * f * t) + 0.25 * np.sin(2 * np.pi * 2 * f * t) * np.exp(-t * 2)
    env = (1 - np.exp(-t * 60)) * np.exp(-t * 0.5) * np.minimum(1, np.maximum(0, (dur - t) / 0.25))
    return s * env


def kick():
    t = tvec(0.45)
    f = 46 + 80 * np.exp(-t * 32)
    return np.sin(2 * np.pi * np.cumsum(f) / SR) * np.exp(-t * 8) * (1 - np.exp(-t * 900))


def shaker():
    t = tvec(0.09)
    n = rng.standard_normal(len(t))
    n = np.diff(n, prepend=0)
    return n * np.exp(-t * 55) * 0.5


def reverb(x, seconds=3.2, seed=1):
    t = tvec(seconds)
    r = np.random.default_rng(seed).standard_normal(len(t)) * np.exp(-t * 2.0)
    k = 24
    r = np.convolve(r, np.ones(k) / k, mode="same")          # darker tail
    r[:int(0.012 * SR)] = 0                                    # small predelay
    n = len(x) + len(r)
    size = 1 << (n - 1).bit_length()
    y = np.fft.irfft(np.fft.rfft(x, size) * np.fft.rfft(r, size), size)[:len(x)]
    return y / (np.max(np.abs(y)) + 1e-9)


def add(buf, sig, at, gain=1.0):
    i = int(at * SR)
    if i >= len(buf):
        return
    j = min(len(buf), i + len(sig))
    buf[i:j] += sig[:j - i] * gain


def make(total, intro, outro, path):
    n = int((total + 0.5) * SR)
    L = {k: np.zeros(n) for k in ("pad", "keys_l", "keys_r", "bass", "drums", "mel")}
    groove_start = intro
    groove_end = total - outro
    bars = int(np.ceil(groove_end / BAR)) + 1
    kicks = []
    for b in range(bars):
        t0 = b * BAR
        if t0 >= groove_end:
            break
        ci = b % 4
        chord = CHORDS[ci]
        dur = min(BAR + 1.8, groove_end - t0 + 2.0)
        for note in chord[:4]:
            add(L["pad"], pad(note, dur), t0, 0.22)
        in_groove = t0 + 0.01 >= groove_start - BAR * 0.5
        if in_groove:
            add(L["bass"], bass(ROOTS[ci], BAR * 0.95), t0, 0.5)
            add(L["bass"], bass(ROOTS[ci], BEAT * 1.4), t0 + 2.5 * BEAT, 0.28)
        # arpeggio: very sparse under the title, full eighths once the picture starts
        pattern = [0, 2, 4, 3, 1, 3, 2, 4]
        for e in range(8):
            te = t0 + e * BEAT / 2 + rng.uniform(-0.006, 0.006)
            if te >= groove_end:
                break
            if not in_groove and e % 4:
                continue
            note = chord[pattern[e]] + 12
            vel = (0.55 if e % 2 else 0.8) * (0.6 if not in_groove else 1.0)
            add(L["keys_l" if e % 2 == 0 else "keys_r"], epiano(note, vel=vel), te, 0.2)
        # drums enter one bar after the picture
        if t0 >= groove_start + BAR - 0.01 and t0 + BAR <= groove_end + 0.01:
            for bt in (0, 2):
                add(L["drums"], kick(), t0 + bt * BEAT, 0.55)
                kicks.append(t0 + bt * BEAT)
            for e in range(8):
                add(L["drums"], shaker(), t0 + e * BEAT / 2 + (0.012 if e % 2 else 0), 0.06 if e % 2 else 0.035)
        # a small melody every other bar in the middle part
        if in_groove and b % 2 == 1 and t0 >= groove_start + 2 * BAR:
            top = chord[-1] + 12
            for k, (off, step) in enumerate(((0, 0), (1.5, -3), (2.0, -5), (3.0, -1))):
                add(L["mel"], epiano(top + step, dur=3.0, vel=0.7), t0 + off * BEAT, 0.16)
    # ending: one wide chord that rings out under the end card
    for i, note in enumerate(LAST):
        add(L["pad"], pad(note, outro + 0.5), groove_end + i * 0.03, 0.2)
        add(L["keys_l" if i % 2 else "keys_r"], epiano(note + 12 if note < 60 else note, dur=4.5, vel=0.7),
            groove_end + i * 0.07, 0.2)
    add(L["bass"], bass(29, outro), groove_end, 0.45)

    # gentle pumping of the pad against the kick
    duck = np.ones(n)
    tt = np.arange(n) / SR
    for k in kicks:
        i = int(k * SR)
        j = min(n, i + int(0.5 * SR))
        duck[i:j] = np.minimum(duck[i:j], 1 - 0.3 * np.exp(-(tt[i:j] - k) * 7))
    pad_sig = lowpass(L["pad"] * duck, 2600)
    keys_l = L["keys_l"] + 0.35 * L["keys_r"]
    keys_r = L["keys_r"] + 0.35 * L["keys_l"]
    dry_l = pad_sig * 0.9 + keys_l + L["bass"] + L["drums"] + L["mel"] * 0.8
    dry_r = pad_sig * 0.9 + keys_r + L["bass"] + L["drums"] + L["mel"] * 1.0
    send = pad_sig * 0.6 + (L["keys_l"] + L["keys_r"]) * 0.7 + L["mel"] * 1.2
    wl, wr = reverb(send, seed=1), reverb(send, seed=2)
    wet_gain = 0.32 * np.max(np.abs(send))
    out = np.stack([dry_l + wl * wet_gain, dry_r + wr * wet_gain], axis=1)
    # master: fade in, fade out, soft limit, -1 dB peak
    fade_in = np.minimum(1, tt / 1.2)[:, None]
    fade_out = np.clip((total - tt) / 2.2, 0, 1)[:, None]
    out = out * fade_in * fade_out
    out = np.tanh(out / (np.max(np.abs(out)) + 1e-9) * 1.25)
    out = out / np.max(np.abs(out)) * 0.89
    pcm = (out * 32767).astype("<i2")
    with wave.open(path, "wb") as w:
        w.setnchannels(2)
        w.setsampwidth(2)
        w.setframerate(SR)
        w.writeframes(pcm.tobytes())
    return path


if __name__ == "__main__":
    import sys
    make(float(sys.argv[1]), float(sys.argv[2]), float(sys.argv[3]), sys.argv[4])
