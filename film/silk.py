"""Paints the dark red silk behind the phone. usage: python3 film/silk.py OUT.png"""
import sys
import numpy as np
from PIL import Image, ImageFilter

W, H = 1200, 675
x, y = np.meshgrid(np.linspace(0, 1, W), np.linspace(0, 1, H))

def noise(sx, sy, seed):
    grid = np.random.default_rng(seed).random((sy + 3, sx + 3)).astype('float32')
    return np.asarray(Image.fromarray(grid).resize((W, H), Image.BICUBIC))

warp = noise(3, 2, 1) - .5
folds = np.sin(9 * (x * 1.3 + y * .55 + warp * .9)) + .45 * np.sin(17 * (x - y * .35 + (noise(4, 3, 5) - .5) * .6))
gy, gx = np.gradient(folds)
gx, gy = gx * 42, gy * 42
n = 1 / np.sqrt(gx ** 2 + gy ** 2 + 1)
light = np.clip((-.62 * gx - .5 * gy + .35) * n, 0, 1)
shine = np.clip((-.5 * gx - .35 * gy + .78) * n, 0, 1) ** 18
rgb = np.stack([.006 + .16 * light ** 1.6 + .30 * shine, .001 + .004 * light + .012 * shine, .002 + .008 * light + .016 * shine], -1)
img = Image.fromarray((np.clip(rgb, 0, 1) ** (1 / 2.2) * 255).astype('uint8')).resize((2400, 1350), Image.BICUBIC)
img.filter(ImageFilter.GaussianBlur(3)).save(sys.argv[1])
