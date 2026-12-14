#!/usr/bin/env python3
"""Subprocess-isolated LaMa (Apache-2.0) inpainting worker.

Dilates the foreground mask slightly to eliminate boundary halos, then inpaints
the occluded background behind the subject so 2.5D parallax motion reveals clean scenery.
"""

from __future__ import annotations

import argparse
import json
import os
import sys

import cv2
import numpy as np
from PIL import Image
from simple_lama_inpainting import SimpleLama
import torch


def main() -> int:
    parser = argparse.ArgumentParser(description="LaMa background hole inpainting worker")
    parser.add_argument("--input", required=True, help="Original RGB image path")
    parser.add_argument("--mask", required=True, help="Foreground mask PNG (white = hole to fill)")
    parser.add_argument("--output", required=True, help="Inpainted background PNG path")
    parser.add_argument("--dilate-px", type=int, default=14, help="Mask dilation radius in pixels")
    args = parser.parse_args()

    if not os.path.isfile(args.input) or not os.path.isfile(args.mask):
        print(json.dumps({"ok": False, "error": "Input image or mask not found"}))
        return 1

    image = Image.open(args.input).convert("RGB")
    mask_arr = np.array(Image.open(args.mask).convert("L"), dtype=np.uint8)
    binary = (mask_arr > 40).astype(np.uint8) * 255

    if args.dilate_px > 0:
        k = args.dilate_px * 2 + 1
        kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (k, k))
        binary = cv2.dilate(binary, kernel, iterations=1)

    mask_img = Image.fromarray(binary, mode="L")
    device = torch.device("cuda" if torch.cuda.is_available() else "cpu")
    simple_lama = SimpleLama(device=device)
    result = simple_lama(image, mask_img)
    if result.size != image.size:
        result = result.resize(image.size, Image.Resampling.LANCZOS)

    os.makedirs(os.path.dirname(os.path.abspath(args.output)), exist_ok=True)
    tmp = f"{args.output}.tmp.png"
    result.save(tmp)
    os.replace(tmp, args.output)

    print(
        json.dumps(
            {
                "ok": True,
                "device": str(device),
                "width": result.size[0],
                "height": result.size[1],
                "dilate_px": args.dilate_px,
                "output": os.path.abspath(args.output),
            }
        )
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
