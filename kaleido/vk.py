"""Vulkan backend for 1x ESRGAN-style models (ArtClarity etc.), through ncnn.

ncnn runs on any Vulkan GPU (Mesa RADV on the Radeon iGPU here), with no ROCm and no CUDA. A spandrel
RRDBNet is turned into ncnn's .param/.bin by walking its modules (no ONNX or pnnx step), and the result is
cached in .cache/ncnn/. After converting, the net is checked against torch on a random patch, so an
architecture variant this converter does not understand fails loudly instead of giving a wrong picture.

Only 1x models of the plain RRDBNet shape (conv, shortcut block of RRDBs, conv, leaky relu, conv) work;
the 4x upscaler (a DAT transformer) does not, so the source upscale stays on torch.

ncnn gotchas: its Python Mat shares memory with the numpy array it was made from, and an extracted
blob dies with the extractor, so inputs are kept alive and outputs are copied inside the `with` block.
"""

from __future__ import annotations

import struct
import sys
from collections import Counter
from pathlib import Path

import numpy as np

from .models import ROOT, _torch

NCNN_DIR = ROOT / ".cache" / "ncnn"
_NETS: dict = {}


def _ncnn():
    try:
        import ncnn
    except ImportError:
        raise SystemExit("the Vulkan backend needs ncnn:  uv run --extra models kaleido ...")
    return ncnn


# ---- conversion --------------------------------------------------------------------------------

class _Graph:
    def __init__(self):
        self.layers: list[tuple] = []  # (type, name, inputs, outputs, params)
        self.weights = bytearray()
        self.n = 0

    def blob(self) -> str:
        self.n += 1
        return f"b{self.n}"

    def conv(self, mod, x: str) -> str:
        w = mod.weight.detach().cpu().numpy().astype(np.float32)
        b = mod.bias.detach().cpu().numpy().astype(np.float32)
        if w.shape[2:] != (3, 3) or mod.padding != (1, 1) or mod.stride != (1, 1) or mod.dilation != (1, 1) or mod.groups != 1:
            raise ValueError("only plain 3x3 convolutions are supported")
        self.weights += struct.pack("<I", 0) + w.tobytes() + b.tobytes()  # tag 0 = raw float32 weights, then the bias
        out = self.blob()
        self.layers.append(("Convolution", f"conv{self.n}", [x], [out], f"0={w.shape[0]} 1=3 11=3 4=1 14=1 5=1 6={w.size}"))
        return out

    def lrelu(self, x: str, slope: float = 0.2) -> str:
        out = self.blob()
        self.layers.append(("ReLU", f"act{self.n}", [x], [out], f"0={slope}"))
        return out

    def cat(self, xs: list[str]) -> str:
        out = self.blob()
        self.layers.append(("Concat", f"cat{self.n}", list(xs), [out], "0=0"))
        return out

    def add(self, a: str, b: str) -> str:
        out = self.blob()
        self.layers.append(("BinaryOp", f"add{self.n}", [a, b], [out], "0=0"))
        return out

    def scale(self, x: str, k: float) -> str:
        out = self.blob()
        self.layers.append(("BinaryOp", f"mul{self.n}", [x], [out], f"0=2 1=1 2={k}"))
        return out

    def finish(self) -> str:
        """ncnn wants an explicit Split wherever a blob is read more than once."""
        uses = Counter(b for layer in self.layers for b in layer[2])
        seen: Counter = Counter()
        out_layers = []
        for typ, name, ins, outs, params in self.layers:
            new_ins = []
            for b in ins:
                if uses[b] > 1:
                    new_ins.append(f"{b}_s{seen[b]}")
                    seen[b] += 1
                else:
                    new_ins.append(b)
            out_layers.append((typ, name, new_ins, outs, params))
            for o in outs:
                if uses[o] > 1:
                    out_layers.append(("Split", f"split_{o}", [o], [f"{o}_s{k}" for k in range(uses[o])], ""))
        blobs = {b for layer in out_layers for b in layer[2] + layer[3]}
        lines = ["7767517", f"{len(out_layers)} {len(blobs)}"]
        for typ, name, ins, outs, params in out_layers:
            lines.append(f"{typ:<12} {name:<12} {len(ins)} {len(outs)} {' '.join(ins)} {' '.join(outs)} {params}".rstrip())
        return "\n".join(lines) + "\n"


def _build(desc) -> tuple[str, bytes]:
    torch, _ = _torch()
    nn = torch.nn
    seq = getattr(desc.model, "model", None)
    kinds = [type(c).__name__ for c in seq] if isinstance(seq, nn.Sequential) else []
    if desc.scale != 1 or kinds != ["Conv2d", "ShortcutBlock", "Conv2d", "LeakyReLU", "Conv2d"] or desc.input_channels != 3 or desc.output_channels != 3:
        raise ValueError(f"the Vulkan backend only handles plain 1x RRDBNet models (this one: scale {desc.scale}, layers {kinds})")
    g = _Graph()
    g.layers.append(("Input", "in0", [], ["in0"], ""))

    def rdb(m, x):
        feats = [x]
        for i in (1, 2, 3, 4):
            c = getattr(m, f"conv{i}")
            if len(c) != 2 or not isinstance(c[1], nn.LeakyReLU) or abs(c[1].negative_slope - 0.2) > 1e-6:
                raise ValueError("unexpected dense block")
            feats.append(g.lrelu(g.conv(c[0], g.cat(feats))))
        c5 = m.conv5
        c5 = c5[0] if isinstance(c5, nn.Sequential) else c5
        return g.add(g.scale(g.conv(c5, g.cat(feats)), 0.2), x)

    x = g.conv(seq[0], "in0")
    trunk = x
    sub = seq[1].sub
    for blk in list(sub)[:-1]:
        y = trunk
        for name in ("RDB1", "RDB2", "RDB3"):
            y = rdb(getattr(blk, name), y)
        trunk = g.add(g.scale(y, 0.2), trunk)
    trunk = g.conv(list(sub)[-1], trunk)
    x = g.add(x, trunk)
    x = g.conv(seq[2], x)
    x = g.lrelu(x, float(seq[3].negative_slope))
    g.conv(seq[4], x)
    last = g.layers[-1]  # the net's output blob is called out0
    g.layers[-1] = (last[0], last[1], last[2], ["out0"], last[4])
    return g.finish(), bytes(g.weights)


def _device_index(ncnn) -> int:
    n = ncnn.get_gpu_count()
    for i in range(n):
        name = ncnn.get_gpu_info(i).device_name().lower()
        if not any(s in name for s in ("llvmpipe", "lavapipe", "swiftshader", "software")):
            return i
    raise SystemExit("no hardware Vulkan device found (only a software renderer). Check `vulkaninfo --summary`, or use --post-backend torch")


def _check(net_files: tuple[Path, Path], desc, fp16: bool) -> None:
    """Compare the converted net with torch on a random patch (fp32 always, so it tests the conversion, not fp16)."""
    torch, _ = _torch()
    rng = np.random.default_rng(1)
    patch = rng.random((48, 40, 3), dtype=np.float32)
    fn = _make_fn(*net_files, fp16=False)
    with torch.inference_mode():
        ref = desc.model(torch.from_numpy(patch.transpose(2, 0, 1).copy())[None])[0].numpy().transpose(1, 2, 0)
    err = float(np.abs(fn(patch) - ref).max())
    if err > 1e-3:
        raise ValueError(f"converted model disagrees with torch (max error {err:.3g})")


def _make_fn(param: Path, binf: Path, fp16: bool):
    ncnn = _ncnn()
    net = ncnn.Net()
    net.opt.use_vulkan_compute = True
    net.opt.num_threads = 4
    for k in ("use_fp16_packed", "use_fp16_storage", "use_fp16_arithmetic"):
        setattr(net.opt, k, fp16)
    net.set_vulkan_device(_device_index(ncnn))
    net.load_param(str(param))
    net.load_model(str(binf))

    def run(patch: np.ndarray) -> np.ndarray:
        arr = np.ascontiguousarray(patch.transpose(2, 0, 1))
        inp = ncnn.Mat(arr)  # shares memory with arr, so arr must stay alive until the extractor is done
        with net.create_extractor() as ex:
            ex.input("in0", inp)
            _, o = ex.extract("out0")
            res = np.array(o).copy()
        return res.transpose(1, 2, 0)

    return run


def load(model_path: Path, fp16: bool = True):
    """(scale, fn): fn maps an sRGB float32 HxWx3 patch in [0,1] to the model's output, on the GPU."""
    key = (str(model_path), fp16)
    if key in _NETS:
        return _NETS[key]
    torch, spandrel = _torch()
    desc = spandrel.ModelLoader().load_from_file(str(model_path))
    desc.model.eval()
    stamp = f"{model_path.stem}_{model_path.stat().st_size}"
    param, binf = NCNN_DIR / f"{stamp}.param", NCNN_DIR / f"{stamp}.bin"
    if not (param.exists() and binf.exists()):
        try:
            text, weights = _build(desc)
            NCNN_DIR.mkdir(parents=True, exist_ok=True)
            param.write_text(text)
            binf.write_bytes(weights)
            _check((param, binf), desc, fp16)
        except ValueError as e:
            for f in (param, binf):
                f.unlink(missing_ok=True)
            raise SystemExit(f"cannot use {model_path.name} with --post-backend vulkan: {e}")
        print(f"converted {model_path.name} for Vulkan (cached in {NCNN_DIR.name}/)", file=sys.stderr)
    _NETS[key] = (int(desc.scale), _make_fn(param, binf, fp16))
    return _NETS[key]
