#!/usr/bin/env python3
"""Generate 5 seamless 32s warm stereo ambient BGM tracks into static/bgm/."""
import math
import os
import subprocess
import tempfile
import wave
import struct

OUT_DIR = "/home/ubuntu/reels-studio-kit/static/bgm"
os.makedirs(OUT_DIR, exist_ok=True)
SR = 48000
DUR = 32.0

TRACKS = {
    "doc-cinematic": [
        (0, 8,  [130.81, 196.00, 233.08, 311.13]),  # Cm7
        (8, 16, [116.54, 174.61, 207.65, 293.66]),  # Bb6
        (16, 24,[103.83, 155.56, 196.00, 261.63]),  # Abmaj7
        (24, 32,[98.00,  146.83, 196.00, 246.94]),  # G7sus/G
    ],
    "mystery-history": [
        (0, 8,  [146.83, 220.00, 261.63, 329.63]),  # Dm9
        (8, 16, [130.81, 196.00, 246.94, 293.66]),  # Cmaj9
        (16, 24,[116.54, 174.61, 220.00, 261.63]),  # Bbmaj7
        (24, 32,[110.00, 164.81, 220.00, 277.18]),  # A
    ],
    "science-curious": [
        (0, 8,  [174.61, 220.00, 261.63, 329.63]),  # Fmaj7
        (8, 16, [196.00, 246.94, 293.66, 349.23]),  # G6
        (16, 24,[164.81, 196.00, 246.94, 329.63]),  # Em7
        (24, 32,[146.83, 220.00, 261.63, 349.23]),  # Dm7
    ],
    "cheerful-lofi": [
        (0, 8,  [196.00, 246.94, 293.66, 369.99]),  # Gmaj7
        (8, 16, [164.81, 196.00, 246.94, 293.66]),  # Em7
        (16, 24,[130.81, 164.81, 196.00, 246.94]),  # Cmaj7
        (24, 32,[146.83, 220.00, 261.63, 329.63]),  # D9sus
    ],
    "tech-minimal": [
        (0, 8,  [110.00, 164.81, 220.00, 261.63]),  # Am
        (8, 16, [130.81, 196.00, 261.63, 329.63]),  # C
        (16, 24,[146.83, 220.00, 293.66, 349.23]),  # Dm
        (24, 32,[110.00, 164.81, 220.00, 246.94]),  # Asus2
    ],
}

def render_track(name: str, chords: list) -> None:
    n_samples = int(SR * DUR)
    with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as tf:
        wav_path = tf.name
    with wave.open(wav_path, "wb") as wf:
        wf.setnchannels(2)
        wf.setsampwidth(2)
        wf.setframerate(SR)
        frames = bytearray()
        for i in range(n_samples):
            t = i / SR
            l_val = 0.0
            r_val = 0.0
            for c_start, c_end, freqs in chords:
                if c_start <= t < c_end:
                    local_t = t - c_start
                    seg_len = c_end - c_start
                    # Smooth crossfade envelope per chord
                    env = min(1.0, local_t / 1.2) * min(1.0, (seg_len - local_t) / 1.2)
                    # Gentle breathing LFO
                    lfo = 0.85 + 0.15 * math.sin(2 * math.pi * 0.25 * t)
                    for idx, f in enumerate(freqs):
                        detune = 1.0 + (0.0018 if idx % 2 == 0 else -0.0018)
                        s1 = math.sin(2 * math.pi * f * t)
                        s2 = math.sin(2 * math.pi * (f * detune) * t + 0.4)
                        l_val += (0.7 * s1 + 0.3 * s2) * env * lfo
                        r_val += (0.3 * s1 + 0.7 * s2) * env * lfo
                    break
            # Seamless loop edge fade (0.5s)
            edge = min(1.0, t / 0.5) * min(1.0, (DUR - t) / 0.5)
            l_i = max(-32767, min(32767, int(l_val * 2400 * edge)))
            r_i = max(-32767, min(32767, int(r_val * 2400 * edge)))
            frames.extend(struct.pack("<hh", l_i, r_i))
        wf.writeframes(bytes(frames))

    out_mp3 = os.path.join(OUT_DIR, f"{name}.mp3")
    subprocess.run([
        "ffmpeg", "-y", "-i", wav_path,
        "-af", "lowpass=f=1800,aecho=0.8:0.88:60:0.25",
        "-c:a", "libmp3lame", "-b:a", "192k", out_mp3
    ], check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    os.unlink(wav_path)
    print("Generated:", out_mp3)

for name, chords in TRACKS.items():
    render_track(name, chords)
