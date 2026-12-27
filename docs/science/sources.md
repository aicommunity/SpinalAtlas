# Источники

## Как цитировать

1. **Атлас**, если вы используете карту пластин: Veshchitskii A., Shkorbatova P., Merkulyeva N. Neurochemical atlas of the cat spinal cord. *Front. Neuroanat.* 2022; 16: 1034395. [doi:10.3389/fnana.2022.1034395](https://doi.org/10.3389/fnana.2022.1034395)
2. **Программу**: данные для ссылки лежат в файле `CITATION.cff`.
3. **Нейросети**, если вы искали нейроны:
    - Pachitariu M., Rariden M., Stringer C. Cellpose-SAM: superhuman generalization for cellular segmentation. *bioRxiv* 2025. [doi:10.1101/2025.04.28.651001](https://doi.org/10.1101/2025.04.28.651001)
    - Schmidt U., Weigert M., Broaddus C., Myers G. Cell detection with star-convex polygons. *MICCAI* 2018. [doi:10.1007/978-3-030-00934-2_30](https://doi.org/10.1007/978-3-030-00934-2_30)

## На чём основаны методы

- Rexed B. A cytoarchitectonic atlas of the spinal cord in the cat. *J. Comp. Neurol.* 1954; 100: 297–379. [doi:10.1002/cne.901000205](https://doi.org/10.1002/cne.901000205)
- Lyakhovetskii V. et al., 2025: определение сегмента по форме серого вещества. [doi:10.31857/S0869813925060101](https://doi.org/10.31857/S0869813925060101)
- Liang L. и др.: набор SPARC 482, МРТ шести кошек с обведённым серым и белым веществом и подписанными корешками, CC BY 4.0; две независимые кошки для проверки уровня, а контуры всех шести — для обучения сети, которая проверяет контур. Снимки в поставку не входят. [doi:10.26275/mwdy-ycay](https://doi.org/10.26275/mwdy-ycay)
- Harnie J. и др.: трёхмерная модель спинного мозга кошки, 152 сечения для выбора метода сравнения и калибровки уровня. Сечения использованы и для обучения сети проверки контура. [Zenodo 15333383](https://doi.org/10.5281/zenodo.15333383), CC BY 4.0. Модель в поставку не входит.

## Лицензии

| Что | Лицензия |
|---|---|
| Код SpinalAtlas | MIT |
| Схемы, границы, карта мотонейронов и рисунки на их основе | CC BY 4.0, нужна ссылка на статью |
| Сеть, проверяющая контур (`outline-*.onnx`), и формы для её обучения | CC BY 4.0, как у исходных данных |
| Веса StarDist | BSD-3-Clause |
| Веса Cellpose-SAM | BSD-3-Clause; обучающие данные — CC BY-NC |

Из-за последней строки поиск нейронов предназначен для **некоммерческой научной работы**. Полный список — в файле `THIRD_PARTY_NOTICES.md`.
