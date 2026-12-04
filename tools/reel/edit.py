"""Cut a vertical promo reel: generated clips + Kokoro voiceover + captions + a synthesized score.

python edit.py <reel> <clips_dir> <voice_wav> <out.mp4>
The voice .json next to the .wav gives each line's timing; EDL below maps lines to clips.
Output: 1080x1920, 30 fps, H.264 + AAC, ready for Reels / TikTok / Shorts.
"""
import json, math, re, subprocess, sys
from pathlib import Path
import imageio.v3 as iio
import imageio_ffmpeg
import numpy as np
import soundfile as sf
from PIL import Image, ImageDraw, ImageFilter, ImageFont

W, H, FPS, SR = 1080, 1920, 30, 44100
FONT = "C:/Windows/Fonts/seguibl.ttf"   # Segoe UI Black
FONT2 = "C:/Windows/Fonts/segoeuib.ttf"
END_CARD = 2.6                           # seconds of end card after the voice

# per reel: one entry per voiceover line -> clips that share that line's time (in order)
EDL = {
    "reel_a": [["01_descent"], ["02_visor", "03_walk"], ["04_heal", "05_burn", "06_night"],
               ["07_drone", "09_ice"], ["08_jungle"], ["10_finale"]],
    "reel_b": [["01_descent"], ["04_heal", "05_burn"], ["06_night"], ["10_finale"]],
}
TITLE_LINE = {"reel_a": 4, "reel_b": 3}  # the line during which the big title appears


def load_clip(path):
    frames = iio.imread(path, plugin="pyav")
    return frames  # (n, h, w, 3) at 24 fps


def fit(frame):
    im = Image.fromarray(frame)
    s = max(W / im.width, H / im.height)
    im = im.resize((round(im.width * s), round(im.height * s)), Image.LANCZOS)
    l, t = (im.width - W) // 2, (im.height - H) // 2
    return im.crop((l, t, l + W, t + H))


XFADE = 0.3
# soft darkening toward the bottom so captions stay readable (a gradient, no visible edge)
_a = np.clip((np.arange(H) / H - 0.5) / 0.5, 0, 1) ** 1.5 * 110
SHADE = Image.fromarray(np.dstack([np.zeros((H, W, 3), np.uint8),
                                   np.repeat(_a.astype(np.uint8)[:, None], W, 1)]), "RGBA")


def shot_frame(seg, t, clips):
    """Frame of a shot at reel time t: played from its start, slowed down (with frame blending, so
    slow motion stays smooth) when its slot is longer than the clip, plus a slow push-in."""
    t0, t1, name = seg
    frames = clips[name]
    span = t1 - t0
    rate = min(1.0, (len(frames) / 24) / span)
    pos = min(len(frames) - 1.001, max(0.0, (t - t0) * rate * 24))
    k, f = int(pos), pos - int(pos)
    fr = frames[k].astype(np.float32) * (1 - f) + frames[min(k + 1, len(frames) - 1)].astype(np.float32) * f
    im = fit(fr.astype(np.uint8)).convert("RGBA")
    z = 1.0 + 0.06 * min(1.0, max(0.0, (t - t0) / span))
    zw, zh = int(W / z), int(H / z)
    return im.crop(((W - zw) // 2, (H - zh) // 2, (W - zw) // 2 + zw, (H - zh) // 2 + zh)).resize((W, H), Image.LANCZOS)


def chunks(line):
    """TikTok-style caption chunks: at most 3 words, breaking after punctuation."""
    out, cur = [], []
    for w in line.split():
        cur.append(w)
        if len(cur) == 3 or w[-1] in ".,?!":
            out.append(" ".join(cur)); cur = []
    if cur:
        out.append(" ".join(cur))
    return out


def text_layer(text, size, y, font=FONT, fill=(255, 255, 255), stroke=10, glow=None):
    layer = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    f = ImageFont.truetype(font, size)
    d = ImageDraw.Draw(layer)
    lines, cur = [], ""
    for w in text.split():  # wrap to 88% of the width
        t = (cur + " " + w).strip()
        if d.textlength(t, font=f) > W * 0.88 and cur:
            lines.append(cur); cur = w
        else:
            cur = t
    lines.append(cur)
    lh = size * 1.12
    for i, ln in enumerate(lines):
        tw = d.textlength(ln, font=f)
        d.text(((W - tw) / 2, y + i * lh), ln, font=f, fill=fill, stroke_width=stroke, stroke_fill=(10, 6, 30))
    if glow:
        g = layer.filter(ImageFilter.GaussianBlur(18))
        tint = Image.new("RGBA", (W, H), glow + (0,))
        tint.putalpha(g.getchannel("A"))
        base = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        base.alpha_composite(tint); base.alpha_composite(tint); base.alpha_composite(layer)
        return base
    return layer


def score(dur, cuts, title_t):
    """Original ambient score: an evolving minor-9 pad, a pulse, a riser into the title and
    sub-bass impacts on every cut. All synthesized here, so there is nothing to license."""
    t = np.arange(int(dur * SR)) / SR
    pad = np.zeros_like(t)
    for f0, amp in [(55.0, 0.5), (82.41, 0.35), (110.0, 0.3), (130.81, 0.22), (164.81, 0.18), (246.94, 0.12)]:
        for det in (-0.6, 0.0, 0.7):
            ph = np.random.default_rng(int(f0)).uniform(0, 6.28)
            pad += amp * np.sin(2 * np.pi * (f0 + det) * t + ph + 0.4 * np.sin(2 * np.pi * 0.11 * t))
    pad *= 0.55 + 0.45 * np.sin(2 * np.pi * 0.07 * t - 1.2) ** 2
    pad *= np.clip(t / 1.2, 0, 1)
    # gentle 8th-note pulse that builds over the reel
    beat = 60 / 100 / 2
    env = np.exp(-((t % beat) / 0.06))
    pulse = np.sin(2 * np.pi * 220 * t) * env * np.clip((t - 2) / (dur - 2), 0, 1) * 0.25
    # riser into the title
    r = np.clip((t - (title_t - 3.0)) / 3.0, 0, 1) * (t < title_t)
    noise = np.random.default_rng(3).normal(0, 1, len(t))
    noise = np.convolve(noise, np.ones(8) / 8, mode="same")
    riser = noise * r ** 2 * 0.35 + np.sin(2 * np.pi * (200 + 600 * r) * t) * r ** 3 * 0.12
    # impacts
    hits = np.zeros_like(t)
    for c, big in [(c, False) for c in cuts] + [(title_t, True)]:
        m = t >= c
        tt = t[m] - c
        f = 90 * np.exp(-tt * 6) + 38
        amp = (1.0 if big else 0.22) * np.exp(-tt * (2.2 if big else 5.0))
        hits[m] += amp * np.sin(2 * np.pi * np.cumsum(f) / SR)
    mix = pad * 0.10 + pulse + riser + hits * 0.6
    fade = np.clip((dur - t) / 1.5, 0, 1)
    return (mix * fade / max(1e-6, np.abs(mix).max()) * 0.5).astype(np.float32)


def main():
    reel, clips_dir, voice_wav, out = sys.argv[1], Path(sys.argv[2]), Path(sys.argv[3]), Path(sys.argv[4])
    vo = json.loads(voice_wav.with_suffix(".json").read_text())
    cues = vo["cues"]
    total = vo["duration"] + END_CARD
    # timeline: [(t0, t1, clip_name)]
    timeline = []
    for i, names in enumerate(EDL[reel]):
        t0 = 0.0 if i == 0 else cues[i]["start"] - 0.15
        t1 = (cues[i + 1]["start"] - 0.15) if i + 1 < len(cues) else total
        # cut where the speech does: split the line into as many sentence groups as it has shots,
        # timed by text length (speech runs at a roughly constant rate)
        sents = [x for x in re.split(r"(?<=[.?!,])\s+", cues[i]["text"]) if x]
        k_n = len(names)
        groups = [" ".join(sents[g * len(sents) // k_n:(g + 1) * len(sents) // k_n]) for g in range(k_n)] \
            if len(sents) >= k_n else [cues[i]["text"]] * k_n
        total_chars = sum(len(g) for g in groups)
        speech0, speech1 = cues[i]["start"], cues[i]["end"]
        bounds, acc = [t0], 0
        for g in groups[:-1]:
            acc += len(g)
            bounds.append(speech0 + (speech1 - speech0) * acc / total_chars - 0.1)
        bounds.append(t1)
        for k, n in enumerate(names):
            timeline.append((bounds[k], bounds[k + 1], n))
    clips = {n: load_clip(clips_dir / f"{n}.mp4") for _, _, n in timeline}
    # captions: chunk times proportional to their length within each line
    caps = []
    for i, c in enumerate(cues):
        if i == TITLE_LINE[reel]:
            continue
        parts = chunks(c["text"])
        L = sum(len(p) for p in parts)
        t = c["start"]
        for p in parts:
            d = (c["end"] - c["start"]) * len(p) / L
            caps.append((t, t + d + 0.08, p.upper()))
            t += d
    cap_layers = {p: text_layer(p, 104, int(H * 0.66), glow=(120, 60, 255)) for _, _, p in caps}
    tc = cues[TITLE_LINE[reel]]
    title = text_layer("UNKNOWN WORLDS", 150, int(H * 0.36), glow=(0, 220, 255))
    sub_parts = tc["text"].split(". ", 1)
    subtitle = text_layer(sub_parts[-1].rstrip(".").upper(), 62, int(H * 0.36) + 400, font=FONT2, stroke=6)
    end_title = text_layer("UNKNOWN WORLDS", 150, int(H * 0.38), glow=(255, 60, 200))
    end_sub = text_layer("CAN YOUR AGENT SURVIVE?", 64, int(H * 0.38) + 400, font=FONT2, stroke=6)

    tmp = out.with_suffix(".video.mp4")
    writer = imageio_ffmpeg.write_frames(str(tmp), (W, H), fps=FPS, codec="libx264", quality=None, macro_block_size=1,
                                         output_params=["-crf", "18", "-preset", "slow"])
    writer.send(None)
    n_frames = int(total * FPS)
    for fi in range(n_frames):
        t = fi / FPS
        si = next((i for i, s in enumerate(timeline) if s[0] <= t < s[1]), len(timeline) - 1)
        im = shot_frame(timeline[si], t, clips)
        # smooth 0.3 s crossfade from the previous shot (which keeps playing underneath)
        since = t - timeline[si][0]
        if si > 0 and since < XFADE:
            prev = shot_frame(timeline[si - 1], t, clips)
            im = Image.blend(prev, im, since / XFADE)
        # vignette-ish darkening behind captions
        im.alpha_composite(SHADE)
        if tc["start"] - 0.1 <= t < tc["end"] + 0.5:
            a = min(1.0, (t - tc["start"] + 0.1) / 0.25)
            s = 1.0 + 0.25 * max(0.0, 1 - a)
            tl = title if s < 1.01 else title.resize((int(W * s), int(H * s))).crop(
                (int(W * (s - 1) / 2), int(H * (s - 1) / 2), int(W * (s - 1) / 2) + W, int(H * (s - 1) / 2) + H))
            im.alpha_composite(Image.blend(Image.new("RGBA", (W, H), (0, 0, 0, 0)), tl, a))
            if t > tc["start"] + 0.9:
                im.alpha_composite(subtitle)
        elif t >= vo["duration"] - 0.1:
            a = min(1.0, (t - vo["duration"] + 0.1) / 0.4)
            dark = Image.new("RGBA", (W, H), (8, 4, 24, int(150 * a)))
            im.alpha_composite(dark)
            im.alpha_composite(Image.blend(Image.new("RGBA", (W, H), (0, 0, 0, 0)), end_title, a))
            im.alpha_composite(Image.blend(Image.new("RGBA", (W, H), (0, 0, 0, 0)), end_sub, a))
        else:
            for c0, c1, p in caps:
                if c0 <= t < c1:
                    pop = min(1.0, (t - c0) / 0.08)
                    layer = cap_layers[p]
                    if pop < 1:
                        s = 0.85 + 0.15 * pop
                        sm = layer.resize((int(W * s), int(H * s)))
                        layer = Image.new("RGBA", (W, H), (0, 0, 0, 0))
                        layer.alpha_composite(sm, (int(W * (1 - s) / 2), int(H * 0.66 * (1 - s))))
                    im.alpha_composite(layer)
                    break
        writer.send(np.asarray(im.convert("RGB")).tobytes())
    writer.close()

    # audio: voice over the score, with the score ducked under speech
    voice, vsr = sf.read(voice_wav)
    if voice.ndim > 1:
        voice = voice.mean(1)
    voice = np.interp(np.arange(int(len(voice) * SR / vsr)) * vsr / SR, np.arange(len(voice)), voice)
    lead = 0.0
    v = np.zeros(int(total * SR)); v[int(lead * SR):int(lead * SR) + len(voice)] = voice[: len(v) - int(lead * SR)]
    cuts = [s[0] for s in timeline[1:]]
    m = score(total, cuts, tc["start"] + lead)
    env = np.convolve((np.abs(v) > 0.02).astype(float), np.ones(int(0.25 * SR)) / int(0.25 * SR), mode="same")
    duck = 1.0 - 0.55 * np.clip(env * 3, 0, 1)
    mix = v * (0.95 / max(1e-6, np.abs(v).max())) + m * duck
    mix /= max(1.0, np.abs(mix).max() / 0.98)
    wav = out.with_suffix(".mix.wav")
    sf.write(wav, np.stack([mix, mix], 1).astype(np.float32), SR)
    ff = imageio_ffmpeg.get_ffmpeg_exe()
    subprocess.run([ff, "-y", "-loglevel", "error", "-i", str(tmp), "-i", str(wav), "-c:v", "copy", "-c:a", "aac",
                    "-b:a", "192k", "-shortest", "-movflags", "+faststart", str(out)], check=True)
    tmp.unlink(); wav.unlink()
    print(out, round(total, 1), "s")


if __name__ == "__main__":
    main()
