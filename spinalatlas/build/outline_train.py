"""Обучение сети контуров с нуля. Настоящие снимки здесь не читаются, учит только `outline_drawn.py`.

python outline_train.py <outline_shapes.npz> <outline.onnx> [зерно] [шагов]
Нужны PyTorch и видеокарта с 8 ГБ памяти; 5000 шагов занимают около получаса.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import torch
import torch.nn.functional as F
from outline_drawn import Drawn
from torch import nn

BATCH = 12


def block(a: int, b: int) -> nn.Sequential:
    return nn.Sequential(nn.Conv2d(a, b, 3, 1, 1, bias=False), nn.BatchNorm2d(b), nn.GELU(), nn.Conv2d(b, b, 3, 1, 1, bias=False), nn.BatchNorm2d(b), nn.GELU())


class Net(nn.Module):
    """U-Net: снимок → стекло, белое, серое и карта канала."""

    def __init__(self, sizes: tuple[int, ...] = (16, 32, 64, 112, 160, 224)):
        super().__init__()
        self.d = nn.ModuleList([block(a, b) for a, b in zip((3,) + sizes, sizes)])
        self.u = nn.ModuleList([block(a + b, b) for a, b in zip(sizes[:0:-1], sizes[-2::-1])])
        self.o = nn.Conv2d(sizes[0], 4, 1)

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        steps = []
        for k, m in enumerate(self.d):
            x = m(F.max_pool2d(x, 2) if k else x)
            steps.append(x)
        for m, q in zip(self.u, steps[-2::-1]):
            x = m(torch.cat([F.interpolate(x, scale_factor=2.0, mode="bilinear", align_corners=False), q], 1))
        return self.o(x)


def normal(x: torch.Tensor) -> torch.Tensor:
    return (x - x.mean((2, 3), keepdim=True)) / (x.std((1, 2, 3), keepdim=True) + 0.05)


def loss(y: torch.Tensor, label: torch.Tensor, spot: torch.Tensor, ask: torch.Tensor, weight: torch.Tensor) -> torch.Tensor:
    y = y.float()
    p, truth = F.softmax(y[:, :3], 1), F.one_hot(label, 3).permute(0, 3, 1, 2)
    dice = 1 - (2 * (p * truth).sum((2, 3)) + 1) / ((p + truth).sum((2, 3)) + 1)
    canal = -(spot.flatten(1) * F.log_softmax(y[:, 3].flatten(1), 1)).sum(1)
    return F.cross_entropy(y[:, :3], label, weight) + dice.mean() + 0.08 * (canal * ask).sum() / ask.sum().clamp(min=1)


def train(shapes: str, seed: int, steps: int) -> nn.Module:
    torch.manual_seed(seed)
    drawn, net = Drawn(shapes, seed=1000 + seed), Net().cuda().to(memory_format=torch.channels_last)
    mean = torch.optim.swa_utils.AveragedModel(net, multi_avg_fn=torch.optim.swa_utils.get_ema_multi_avg_fn(0.998), use_buffers=True)
    opt = torch.optim.AdamW(net.parameters(), 1e-3, weight_decay=0.02)
    rate = torch.optim.lr_scheduler.OneCycleLR(opt, 3e-3, total_steps=steps, pct_start=0.15)
    weight = torch.tensor([1.0, 1.0, 1.3], device="cuda")
    for k in range(1, steps + 1):
        with torch.no_grad():
            x, *truth = drawn(BATCH)
        with torch.autocast("cuda", torch.bfloat16):
            y = net(normal(x).to(memory_format=torch.channels_last))
        value = loss(y, *truth, weight)
        opt.zero_grad(set_to_none=True)
        value.backward()
        torch.nn.utils.clip_grad_norm_(net.parameters(), 5.0)
        opt.step()
        rate.step()
        mean.update_parameters(net)
        if k % 500 == 0:
            print(k, f"потери {value.item():.3f}", flush=True)
    # у усреднённых весов своя статистика слоёв: считаем её заново, иначе сеть отвечает пустотой
    net = mean.module
    layers = [m for m in net.modules() if isinstance(m, nn.BatchNorm2d)]
    for m in layers:
        m.reset_running_stats()
        m.momentum = None
    net.train()
    drawn = Drawn(shapes, seed=4242)
    with torch.no_grad():
        for _ in range(60):
            net(normal(drawn(6)[0]))
    return net.eval()


def main() -> None:
    import onnx
    shapes, out = sys.argv[1], Path(sys.argv[2])
    seed, steps = (int(sys.argv[k]) if len(sys.argv) > k else d for k, d in ((3, 0), (4, 5000)))
    net = train(shapes, seed, steps).cpu().float()
    torch.onnx.export(net, torch.zeros(1, 3, 512, 512), str(out), opset_version=17, input_names=["image"], output_names=["maps"], dynamo=False)
    model = onnx.load(out)
    for key, value in (("source", "SpinalAtlas outline network, CC BY 4.0"), ("config", json.dumps({"seed": seed, "steps": steps}))):
        e = model.metadata_props.add()
        e.key, e.value = key, value
    onnx.save(model, out)
    print(out, out.stat().st_size)


if __name__ == "__main__":
    main()
