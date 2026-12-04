"""Voiceover for the promo reels with Kokoro-82M (Apache-2.0) via kokoro-onnx.

python voice.py <reel> <voice> <out_dir> [speed]
Writes <out_dir>/<reel>_<voice>.wav plus a .json with the start/end time of every line,
which the editor uses to time captions and cuts.
"""
import json, sys
from pathlib import Path
import numpy as np
import soundfile as sf
from kokoro_onnx import Kokoro

HERE = Path(__file__).parent
MODELS = HERE.parents[1] / "downloads" / "models" / "kokoro"
reel, voice, out = sys.argv[1], sys.argv[2], Path(sys.argv[3])
speed = float(sys.argv[4]) if len(sys.argv) > 4 else 1.0
out.mkdir(parents=True, exist_ok=True)
lines = json.loads((HERE / "script.json").read_text())[reel]["lines"]
k = Kokoro(str(MODELS / "kokoro-v1.0.onnx"), str(MODELS / "voices-v1.0.bin"))
chunks, cues, t, sr = [], [], 0.0, 24000
for i, line in enumerate(lines):
    audio, sr = k.create(line, voice=voice, speed=speed, lang="en-us")
    gap = 0.35 if i < len(lines) - 1 else 0.6
    cues.append({"text": line, "start": round(t, 3), "end": round(t + len(audio) / sr, 3)})
    chunks += [audio, np.zeros(int(gap * sr), dtype=audio.dtype)]
    t += len(audio) / sr + gap
wav = np.concatenate(chunks)
name = f"{reel}_{voice}"
sf.write(out / f"{name}.wav", wav, sr)
(out / f"{name}.json").write_text(json.dumps({"duration": round(t, 3), "cues": cues}, indent=1))
print(name, round(t, 2), "s")
