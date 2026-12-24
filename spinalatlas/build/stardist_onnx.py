"""Перевод готовой модели StarDist 2D_versatile_he в ONNX. Запускается один раз в окружении с TensorFlow.

pip install stardist tensorflow-cpu tf2onnx
python stardist_onnx.py <папка модели с config.json и weights_best.h5> <stardist-he.onnx>
Модель: StarDist, Schmidt и Weigert, BSD-3-Clause; обучена на MoNuSeg и TNBC.
"""
import json
import sys
from pathlib import Path


def main() -> None:
    import tensorflow as tf
    import tf2onnx
    from stardist.models import StarDist2D
    src = Path(sys.argv[1]).resolve()
    net = StarDist2D(None, name=src.name, basedir=str(src.parent)).keras_model
    spec = [tf.TensorSpec((1, None, None, 3), tf.float32, name="image")]
    model, _ = tf2onnx.convert.from_function(tf.function(lambda image: dict(zip(("prob", "dist"), net(image, training=False)))), input_signature=spec, opset=17)
    for key, value in (("source", "stardist 2D_versatile_he, BSD-3-Clause"), ("config", json.dumps(json.loads((src / "config.json").read_text())))):
        e = model.metadata_props.add()
        e.key, e.value = key, value
    Path(sys.argv[2]).write_bytes(model.SerializeToString())
    print("входы", [i.name for i in model.graph.input], "выходы", [o.name for o in model.graph.output], Path(sys.argv[2]).stat().st_size)


if __name__ == "__main__":
    main()
