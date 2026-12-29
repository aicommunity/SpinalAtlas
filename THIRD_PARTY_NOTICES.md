# Сторонние материалы / Third-party notices

SpinalAtlas распространяется по лицензии MIT (файл `LICENSE`). Ниже перечислено чужое, что входит в поставку или скачивается ею. Лицензии пакетов Python лежат внутри самих пакетов, а в установщиках Windows ещё и в документации, раздел «Лицензии».

## Данные

| Что | Источник | Лицензия | Что изменено |
|---|---|---|---|
| Схемы и границы атласа (`resources/atlas`), карта мотонейронов по его фотографиям (`resources/sources`), рисунки курса на их основе | Veshchitskii A., Shkorbatova P., Merkulyeva N. Neurochemical atlas of the cat spinal cord. Front. Neuroanat. 2022;16:1034395, doi:10.3389/fnana.2022.1034395 | [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/) | Схемы вырезаны из приложений и сжаты; границы пластин и ядер оцифрованы программой и пока не просмотрены гистологом |
| Поправка определения уровня (`resources/calibration/level.json`) | Lyakhovetskii V. et al., 2025, doi:10.31857/S0869813925060101, рис. 1c | в пакете только числа, посчитанные по рисунку | Попарное сходство силуэтов |

Авторы этих работ не участвовали в создании SpinalAtlas и не отвечают за ошибки оцифровки.

### Данные для исследовательской оценки сегмента

В основу трёх наборов в `spinalatlas/resources` положены открытые материалы по лицензии [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). При распространении производных данных укажите авторов и источники, сохраните ссылку на лицензию и обозначьте внесённые изменения.

- Veshchitskii A., Shkorbatova P., Merkulyeva N. [Neurochemical atlas of the cat spinal cord](https://doi.org/10.3389/fnana.2022.1034395), 2022. Использованы 84 позиции атласа, длины сегментов и площади белого и серого вещества.
- Harnie J. и др. [Трёхмерная модель спинного мозга кошки, Zenodo, версия 1](https://doi.org/10.5281/zenodo.15333383). Из модели получены 152 поперечных сечения.
- Liang L. и др. [SPARC, набор 482](https://doi.org/10.26275/mwdy-ycay). Использованы контуры 115 сечений двух кошек, 68 для животного № 3 и 47 для № 5.

| Набор | Источники и обработка в SpinalAtlas |
|---|---|
| `evidence/donors.npz`, `evidence/model.json` | Все три источника. Контуры преобразованы в нормированные двоичные маски целого среза и его половин. Сохранены доля серого вещества, отношение размеров, коды животных и сегментов, веса признаков и параметры калибровки. |
| `section/atlas.npz`, `section/donor.npz` | По 84 позициям атласа 2022 года рассчитаны признаки формы рогов серого вещества и контуров сечения, а также параметры сравнения. |
| `sequence/reference.csv`, `sequence/atlas.npz`, `sequence/secondary.npz` | По длинам и площадям из атласа 2022 года составлена таблица 84 позиций с расчётными продольными координатами. Для ростральной и каудальной позиций сегментов T4–T7 и T9–T12 вычислены дополнительные признаки формы. |

У нескольких методов общий эталон, а формы тех же животных есть и в архиве для обучения сети проверки контура. Согласие методов само по себе не подтверждает точность на новых животных.

Эти три набора не содержат лабораторных фотографий, исходных томов МРТ, трёхмерных моделей или материалов из статей с закрытым доступом. Лицензия на открытые данные не распространяется на лабораторные снимки и закрытые публикации.

## Нейросети

| Что | Источник | Лицензия | Как поставляется |
|---|---|---|---|
| Сеть, проверяющая контур, `outline-1…3.onnx` | обучена авторами SpinalAtlas на рисунках по формам из трёх работ: Veshchitskii et al., 2022; Harnie et al., doi:10.5281/zenodo.15333383; Liang et al., SPARC 482, doi:10.26275/mwdy-ycay | CC BY 4.0, как у этих данных | входит в пакет; формы — `tools/outline_shapes.npz`, обучение — `spinalatlas/build/outline_train.py` |
| StarDist `2D_versatile_he` | Schmidt U. et al., MICCAI 2018; Weigert M., Schmidt U., 2022 | BSD-3-Clause | входит в пакет, веса переведены в формат ONNX |
| Cellpose-SAM `cpsam_v2` | Pachitariu M., Rariden M., Stringer C., 2025, doi:10.1101/2025.04.28.651001 | код и веса BSD-3-Clause; обучающие данные CC BY-NC | в пакет pip не входит и скачивается при первом расчёте; входит в установщик Full |

**Авторы Cellpose сообщают, что модель обучена на данных с условием некоммерческого использования.** Поэтому поиск нейронов в SpinalAtlas предназначен для некоммерческой научной работы. Для другой цели выясните условия у авторов Cellpose.

## Код

- **EvilEye**, MIT, Copyright (c) 2023 aicommunity. По его образцу сделаны сервер, учётные записи и автозапуск.
- **SmarTrain** и **VirtualComputer**, Copyright (c) 2026 Александр Бахшиев. Из них перенесены показ и проверка уроков, запуск программ ученика и установщик Windows. VirtualComputer распространяется по лицензии MIT.
- **React**, **React DOM**, **Scheduler**, MIT, Copyright (c) Facebook, Inc. and its affiliates.
- **React Router**, MIT, Copyright (c) React Training LLC 2015-2019, Copyright (c) Remix Software Inc. 2020-2021.

Установщики Windows дополнительно содержат CPython (PSF License, сборка python-build-standalone) и Microsoft Visual C++ Redistributable (условия Microsoft).

### Текст лицензии MIT

Permission is hereby granted, free of charge, to any person obtaining a copy of this software and associated documentation files (the "Software"), to deal in the Software without restriction, including without limitation the rights to use, copy, modify, merge, publish, distribute, sublicense, and/or sell copies of the Software, and to permit persons to whom the Software is furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY, FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM, OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE SOFTWARE.

### StarDist

Copyright (c) 2018-2024, Uwe Schmidt, Martin Weigert. All rights reserved.

### Cellpose

Copyright © 2023 Howard Hughes Medical Institute, authored by Carsen Stringer and Marius Pachitariu.

### Текст лицензии BSD-3-Clause

Redistribution and use in source and binary forms, with or without modification, are permitted provided that the following conditions are met:

1. Redistributions of source code must retain the above copyright notice, this list of conditions and the following disclaimer.
2. Redistributions in binary form must reproduce the above copyright notice, this list of conditions and the following disclaimer in the documentation and/or other materials provided with the distribution.
3. Neither the name of the copyright holder nor the names of its contributors may be used to endorse or promote products derived from this software without specific prior written permission.

THIS SOFTWARE IS PROVIDED BY THE COPYRIGHT HOLDERS AND CONTRIBUTORS "AS IS" AND ANY EXPRESS OR IMPLIED WARRANTIES, INCLUDING, BUT NOT LIMITED TO, THE IMPLIED WARRANTIES OF MERCHANTABILITY AND FITNESS FOR A PARTICULAR PURPOSE ARE DISCLAIMED. IN NO EVENT SHALL THE COPYRIGHT HOLDER OR CONTRIBUTORS BE LIABLE FOR ANY DIRECT, INDIRECT, INCIDENTAL, SPECIAL, EXEMPLARY, OR CONSEQUENTIAL DAMAGES (INCLUDING, BUT NOT LIMITED TO, PROCUREMENT OF SUBSTITUTE GOODS OR SERVICES; LOSS OF USE, DATA, OR PROFITS; OR BUSINESS INTERRUPTION) HOWEVER CAUSED AND ON ANY THEORY OF LIABILITY, WHETHER IN CONTRACT, STRICT LIABILITY, OR TORT (INCLUDING NEGLIGENCE OR OTHERWISE) ARISING IN ANY WAY OUT OF THE USE OF THIS SOFTWARE, EVEN IF ADVISED OF THE POSSIBILITY OF SUCH DAMAGE.
