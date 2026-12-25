# SpinalAtlas

[Русская версия](README.ru.md)

SpinalAtlas maps histological sections of the cat spinal cord onto a published atlas. For a section image it estimates the segment level, draws the laminae and nuclei, finds neurons and reports how many lie in each region. It runs as a small server with a web interface, a job queue and a built-in offline course. The interface and the course are in Russian.

> **Research software, alpha.** Laminar borders were digitized by a program and have not yet been reviewed by a histologist. Level estimates are uncertain: on sections of an independent animal the answer was within one segment in 73 % of cases in the enlargements and in 55 % over the whole cord. The report always shows the alternatives.

## What it does

| Stain | Result |
|---|---|
| Myelin | gray and white matter contours, segment probabilities, map of laminae and nuclei with zones of disagreement |
| NeuN | neurons found by Cellpose-SAM and StarDist, the region of each neuron, counts per region |

Work is organised by project, one project per animal. A result can be corrected in two ways: fix the inputs (contour, canal, rotation, known level, neurons) and recompute, or move laminar borders on the section itself. Every result keeps frozen copies of its inputs, so it can be repeated exactly. Accepted results are collected into series, per-animal tables, group comparisons and publication figures (PNG 300 dpi, SVG).

The built-in course teaches a domain specialist to use the program: 14 short lessons in a separate training copy, about 2.5 hours, no server or GPU needed.

## Install

Python 3.10–3.13, Windows or Linux.

The package is not on PyPI yet and the installers are not published. Until then, install from source:

```bash
pip install "spinalatlas @ git+https://github.com/aicommunity/SpinalAtlas"           # server, web interface, course, CPU computations
pip install "spinalatlas[worker] @ git+https://github.com/aicommunity/SpinalAtlas"      # also neural networks for neuron detection (PyTorch)
spinalatlas up --open
```

The interface opens at http://127.0.0.1:8420. No login is needed while the server is reachable only from your own computer.

| Role | Command |
|---|---|
| Whole system on one machine | `spinalatlas up` |
| Interface and course here, computations on another server | `spinalatlas client --server http://host:8420` |
| Extra computing machine, for example with a GPU | `spinalatlas worker --server http://host:8420 --token …` |
| Start automatically | `spinalatlas service install` |

On Windows the installers need neither Python nor the command line.

## Data and licences

The code is under the MIT licence. The atlas plates and borders come from Veshchitskii et al., 2022 ([doi:10.3389/fnana.2022.1034395](https://doi.org/10.3389/fnana.2022.1034395), CC BY 4.0). Cellpose-SAM weights are downloaded on first use; their authors trained them on data licensed for non-commercial use, so neuron detection is meant for **non-commercial research**. Details are in [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).

If you use SpinalAtlas in a publication, cite the atlas article and this program (see [CITATION.cff](CITATION.cff)).
