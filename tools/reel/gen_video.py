"""Generate the reel's landscape clips with Wan 2.2 TI2V-5B (Apache-2.0) through diffusers.

python gen_video.py <out_dir> [shot ...] [--frames 81] [--steps 40] [--seed 7]
Vertical 704x1280 at 24 fps. Existing clips are skipped, so it can be resumed.
"""
import argparse, json, time
from pathlib import Path
import torch
from diffusers import AutoencoderKLWan, WanPipeline
from diffusers.utils import export_to_video

HERE = Path(__file__).parent
MODEL = HERE.parents[1] / "downloads" / "models" / "Wan2.2-TI2V-5B-Diffusers"
ap = argparse.ArgumentParser()
ap.add_argument("out")
ap.add_argument("shots", nargs="*")
ap.add_argument("--frames", type=int, default=81)
ap.add_argument("--steps", type=int, default=40)
ap.add_argument("--seed", type=int, default=7)
ap.add_argument("--width", type=int, default=704)
ap.add_argument("--height", type=int, default=1280)
a = ap.parse_args()
spec = json.loads((HERE / "shots.json").read_text())
names = a.shots or list(spec["shots"])
out = Path(a.out)
out.mkdir(parents=True, exist_ok=True)

vae = AutoencoderKLWan.from_pretrained(MODEL, subfolder="vae", torch_dtype=torch.float32)
pipe = WanPipeline.from_pretrained(MODEL, vae=vae, torch_dtype=torch.bfloat16)
pipe.enable_model_cpu_offload()
try:
    pipe.vae.enable_tiling()
except Exception:
    pass
for name in names:
    dst = out / f"{name}.mp4"
    if dst.exists():
        continue
    prompt = spec["shots"][name].format(astronaut=spec["astronaut"]) + ", " + spec["style"]
    t0 = time.time()
    frames = pipe(prompt=prompt, negative_prompt=spec["negative"], height=a.height, width=a.width,
                  num_frames=a.frames, guidance_scale=5.0, num_inference_steps=a.steps,
                  generator=torch.Generator("cpu").manual_seed(a.seed)).frames[0]
    export_to_video(frames, str(dst), fps=24)
    print(f"{name}: {time.time() - t0:.0f} s", flush=True)
