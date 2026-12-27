"""Верные решения заданий: только для проверки курса, ученику не поставляются."""
P1 = [("""    # ШАГ 1. Загрузите str(image) в проект PROJECT, название NAME, окраска myelin, масштаб 4 мкм на пиксель
    ...""", """    run("section", "add", str(image), "--project", PROJECT, "--name", NAME, "--stain", "myelin", "--um-per-px", "4")"""),
      ('output = ""', 'output = run("section", "process", section[1], "--pipeline", "myelin", "--wait")'),
      ("""# ШАГ 3. Скачайте результат задания job[1] в папку out
...""", """run("job", "download", job[1], "out")""")]
P2 = [("    return {}\n", """    area, count = {}, {}
    for f in features:
        n = f["properties"]["name"]
        area[n] = area.get(n, 0) + shape(f["geometry"]).area * (um_per_px / 1000) ** 2
    for c in cells:
        count[c["region"]] = count.get(c["region"], 0) + 1
    return {n: count.get(n, 0) / a for n, a in area.items()}
""")]
P3 = [("    # Запретите неизвестные параметры\n", '    model_config = {"extra": "forbid"}\n'),
      ("    asymmetry = None\n", """    a, b = float(s["gm"][:, :x].sum()), float(s["gm"][:, x + 1:].sum())
    asymmetry = abs(a - b) / (a + b)
"""), ("lambda p, workspace: []", "lambda p, workspace: [p.image]")]
P4 = [('SERIES = [("L4_M", 1), ("L6_M", 2)]', 'SERIES = [("C5_M", 1), ("T3_R", 2), ("T8_R", 3), ("T12_C", 4), ("L2_R", 5), ("L4_M", 6), ("L6_M", 7), ("S2_M", 8)]'),
      ("accuracy = None\nrefused = None", """near = [r["predicted"] and abs(order.index(r["position"].split("_")[0]) - order.index(r["predicted"])) <= 1 for r in rows]
accuracy = sum(map(bool, near)) / len(near)
refused = sum(r["refused"] for r in rows)"""),
      ("Напишите вывод: что получилось, где программа ошиблась, почему это нельзя переносить на настоящие срезы.",
       "Взяты восемь рисованных срезов из восьми сегментов. Ошибки чаще в грудном отделе, где срезы почти одинаковы. Срезы нарисованы по тому же атласу, поэтому на настоящих срезах точность, вероятно, ниже.")]
FILES = {"p1_console": ("main.py", P1), "p2_python": ("main.py", P2), "p3_task": ("my_task.py", P3), "p4_project": ("main.py", P4)}
