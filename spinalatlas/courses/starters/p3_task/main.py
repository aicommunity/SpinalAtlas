"""Запускает вашу задачу на рисованном срезе, без очереди."""
from pathlib import Path

from my_task import TASK

from spinalatlas.core import io, synthetic
from spinalatlas.core.paths import init_workspace
from spinalatlas.tasks import Context

workspace = init_workspace("workspace")
io.imwrite(workspace / "images" / "a.png", synthetic.section("L4_M", "myelin", seed=1)[0])
out = Path("out").resolve()
out.mkdir(exist_ok=True)
params = TASK.params(image="images/a.png")
print("нужны файлы:", TASK.inputs(params, workspace))
print("результат:", TASK.run(params, Context(workspace, out)))
