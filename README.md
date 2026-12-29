# SpinalAtlas

[Русская версия](README.ru.md)

SpinalAtlas maps histological sections of the cat spinal cord onto a published atlas. For a section image it estimates the segment level, draws the laminae and nuclei, finds neurons and reports how many lie in each region. It runs as a small server with a web interface, a job queue and a built-in offline course. The interface and the course are in Russian.

> **Research software, alpha.** Laminar borders were digitized by a program and have not yet been reviewed by a histologist. For two cats in SPARC dataset 482, 66 of 70 sections in the enlargements were within one segment using supplied MRI contours and known age. The Harnie model (152 sections) was used for calibration. Without age information, 73 % were within one segment in the enlargements and 55 % overall. With age supplied these figures were 75 % and 57 %.

## What it does

| Stain | Result |
|---|---|
| Myelin | gray and white matter contours, segment probabilities, map of laminae and nuclei with zones of disagreement |
| NeuN | neurons found by Cellpose-SAM and StarDist, the region of each neuron, counts per region |

Work is organised by project, one project per animal. A result can be corrected in two ways: fix the inputs (contour, canal, rotation, known level, neurons) and recompute, or move laminar borders on the section itself. New jobs record the original image digest and preserve input annotations. Exact repeats require the original image and compatible software and models. Series can suggest levels before acceptance. Only eligible, accepted maps contribute to the numeric summary.

A missing or unsupported species prevents atlas projection. A refused map has no regional measurements. In 8,280 assignments across adjacent L3–L6 NeuN atlas panels, coarse region agreement was 89.93 % (below the 90 % target) and lamina or nucleus agreement was 80.60 % (no threshold). Cell detection F1 was 0.945 on patches from a single section of one animal. These estimates do not establish end-to-end accuracy on new animals.

The built-in course teaches a domain specialist to use the program: 14 short lessons in a separate training copy, about 2.5 hours, no server or GPU needed.

## Comparing segment estimates in the development version

Use the built-in atlas and myelin sections from one adult cat. Unknown age triggers a warning. These checks are unavailable for kittens, NeuN, other atlases or sections rejected by the main method.

- **[Single section](spinalatlas/help/04-result.md).** Start a fresh calculation with **Рассчитать**. On the map, expand **Дополнительная оценка → Как читать результат**. If estimates disagree, check orientation, contours and the specimen record. A thoracic estimate can be several segments off.
- **[Incomplete series](spinalatlas/help/08-series.md).** Set the image scale for each section before calculation. In **Серия → Координаты срезов**, enter at least two measured positions in mm from a common origin, increasing from head to tail. Leave unknown positions blank. Save and expand **По измерениям** to compare three estimates.

These research estimates can fall outside the specified range. They leave the map and accepted conclusions unchanged. Accuracy on new animals is unknown. Both guides are in Russian.

## Install

Python 3.10–3.13, Windows or Linux.

For the Windows installers, including offline Full CPU, and the Python packages, see the [0.0.2 alpha release notes](RELEASE_NOTES_0.0.2.md#english). To install from source, run these commands in a fresh virtual environment.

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
