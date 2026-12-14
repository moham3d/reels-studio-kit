#!/usr/bin/env python3
"""Subprocess-isolated Depth Anything V2 (Small/Base, Apache-2.0) depth estimator.

Outputs a normalized 16-bit grayscale PNG (`0..65535`, bright = near, dark = far)
and releases 100% of CUDA VRAM upon process exit.
"""

from __future__ import annotations

import argparse
import json
import os
import sys

import cv2
import numpy as np
from PIL import Image
import torch
from transformers import AutoImageProcessor, AutoModelForDepthEstimation

ALLOWED_MODELS = {
    "small": "depth-anything/Depth-Anything-V2-Small-hf",
    "base": "depth-anything/Depth-Anything-V2-Base-hf",
}


def main() -> int:
    parser = argparse.ArgumentParser(description="Depth Anything V2 depth map generator")
    parser.add_argument("--input", required=True, help="Input image path")
    parser.add_argument("--output", required=True, help="Output 16-bit depth PNG path")
    parser.add_argument("--model", default="small", choices=sorted(ALLOWED_MODELS.keys()))
    parser.add_argument("--device", default="auto", choices=["auto", "cuda", "cpu"])
    args = parser.parse_args()

    if not os.path.isfile(args.input):
        print(json.dumps({"ok": False, "error": f"Input not found: {args.input}"}))
        return 1

    use_cuda = args.device == "cuda" or (args.device == "auto" and torch.cuda.is_available())
    device = torch.device("cuda" if use_cuda else "cpu")
    dtype = torch.float16 if use_cuda else torch.float32
    model_id = ALLOWED_MODELS[args.model]

    image = Image.open(args.input).convert("RGB")
    w, h = image.size

    processor = AutoImageProcessor.from_pretrained(model_id)
    model = AutoModelForDepthEstimation.from_pretrained(model_id, torch_dtype=dtype).to(device)
    model.eval()

    inputs = processor(images=image, return_tensors="pt")
    inputs = {k: v.to(device=device, dtype=dtype if v.is_floating_point() else v.dtype) for k, v in inputs.items()}

    with torch.no_grad():
        outputs = model(**inputs)
        predicted = outputs.predicted_depth

    interp = torch.nn.functional.interpolate(
        predicted.unsqueeze(1).float(),
        size=(h, w),
        mode="bicubic",
        align_corners=False,
    ).squeeze()

    depth = interp.cpu().numpy()
    d_min = float(depth.min())
    d_max = float(depth.max())
    if d_max - d_min > 1e-6:
        norm = (depth - d_min) / (d_max - d_min)
    else:
        norm = np.zeros_like(depth, dtype=np.float32)

    depth_u16 = np.clip(norm * 65535.0, 0, 65535).astype(np.uint16)
    os.makedirs(os.path.dirname(os.path.abspath(args.output)), exist_ok=True)
    tmp = f"{args.output}.tmp.png"
    cv2.imwrite(tmp, depth_u16)
    os.replace(tmp, args.output)

    print(
        json.dumps(
            {
                "ok": True,
                "model": model_id,
                "device": str(device),
                "width": w,
                "height": h,
                "output": os.path.abspath(args.output),
            }
        )
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
