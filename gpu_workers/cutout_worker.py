#!/usr/bin/env python3
"""Subprocess-isolated foreground subject cutout worker using BiRefNet (MIT) on PyTorch CUDA.

Runs `ZhengPeng7/BiRefNet_lite` (MIT) natively on PyTorch FP16 CUDA (no ONNXRuntime
CUDA-version mismatch) and releases 100% of VRAM upon process exit.
"""

from __future__ import annotations

import argparse
import json
import os
import sys

import numpy as np
from PIL import Image
import torch
from torchvision import transforms
from transformers import AutoModelForImageSegmentation

MODEL_MAP = {
    "birefnet-general-lite": "ZhengPeng7/BiRefNet_lite",
    "birefnet-general": "ZhengPeng7/BiRefNet",
}


def main() -> int:
    parser = argparse.ArgumentParser(description="BiRefNet PyTorch CUDA foreground cutout worker")
    parser.add_argument("--input", required=True, help="Input image path")
    parser.add_argument("--fg-out", required=True, help="Output RGBA foreground PNG")
    parser.add_argument("--mask-out", required=True, help="Output grayscale mask PNG")
    parser.add_argument("--model", default="birefnet-general-lite")
    parser.add_argument("--device", default="auto", choices=["auto", "cuda", "cpu"])
    args = parser.parse_args()

    if not os.path.isfile(args.input):
        print(json.dumps({"ok": False, "error": f"Input not found: {args.input}"}))
        return 1

    use_cuda = args.device == "cuda" or (args.device == "auto" and torch.cuda.is_available())
    device = torch.device("cuda" if use_cuda else "cpu")
    dtype = torch.float16 if use_cuda else torch.float32
    model_id = MODEL_MAP.get(args.model, args.model)

    img = Image.open(args.input).convert("RGB")
    orig_w, orig_h = img.size

    model = AutoModelForImageSegmentation.from_pretrained(model_id, trust_remote_code=True)
    model.to(device=device, dtype=dtype)
    model.eval()

    transform = transforms.Compose(
        [
            transforms.Resize((1024, 1024)),
            transforms.ToTensor(),
            transforms.Normalize([0.485, 0.456, 0.406], [0.229, 0.224, 0.225]),
        ]
    )
    inp = transform(img).unsqueeze(0).to(device=device, dtype=dtype)

    with torch.no_grad():
        preds = model(inp)[-1].sigmoid().float().cpu()

    pred_pil = transforms.ToPILImage()(preds[0].squeeze())
    mask_pil = pred_pil.resize((orig_w, orig_h), Image.Resampling.BILINEAR).convert("L")

    fg_rgba = img.convert("RGBA")
    fg_rgba.putalpha(mask_pil)

    alpha = np.array(mask_pil, dtype=np.uint8)
    fg_coverage_pct = round(float((alpha > 127).mean() * 100.0), 2)

    os.makedirs(os.path.dirname(os.path.abspath(args.fg_out)), exist_ok=True)
    os.makedirs(os.path.dirname(os.path.abspath(args.mask_out)), exist_ok=True)

    fg_tmp = f"{args.fg_out}.tmp.png"
    mask_tmp = f"{args.mask_out}.tmp.png"
    fg_rgba.save(fg_tmp)
    mask_pil.save(mask_tmp)
    os.replace(fg_tmp, args.fg_out)
    os.replace(mask_tmp, args.mask_out)

    print(
        json.dumps(
            {
                "ok": True,
                "model": model_id,
                "device": str(device),
                "width": orig_w,
                "height": orig_h,
                "fg_coverage_pct": fg_coverage_pct,
                "fg_out": os.path.abspath(args.fg_out),
                "mask_out": os.path.abspath(args.mask_out),
            }
        )
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
