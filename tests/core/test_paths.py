import json

from spinalatlas.core import io, lamina, paths, regions


def test_workspace_choice_and_layout(tmp_path, monkeypatch):
    monkeypatch.delenv(paths.ENV, raising=False)
    root = paths.init_workspace(tmp_path / "Мои срезы")
    first = paths.workspace_id(root)
    assert first and paths.workspace_id(paths.init_workspace(root)) == first  # повторное создание ничего не меняет
    monkeypatch.chdir(root / "images")
    assert paths.workspace() == root  # по метке в родительской папке
    monkeypatch.setenv(paths.ENV, str(tmp_path / "b"))
    assert paths.workspace() == tmp_path / "b"
    with paths.use_workspace(root):
        assert paths.resolve("runs") == root / "runs"
    assert paths.resolve("pkg:atlas/atlas.json").is_file()


def test_own_config_wins_over_builtin(tmp_path):
    with paths.use_workspace(paths.init_workspace(tmp_path)):
        assert io.load_config("atlas")["tolerance"] == 0.05
        (tmp_path / "configs" / "atlas.yaml").write_text("tolerance: 0.1\n", encoding="utf-8")
        assert io.load_config("atlas")["tolerance"] == 0.1


def test_user_edit_overrides_builtin_atlas_and_keeps_it_intact(tmp_path):
    from spinalatlas.core import atlas
    before = (paths.RESOURCES / "atlas" / "regions" / "L4_M.geojson").read_bytes()
    with paths.use_workspace(paths.init_workspace(tmp_path)):
        e = lamina.load_edit("L4_M")
        labels = [("IX" if n == "VIII" else n, tuple(xy)) for n, xy in e["labels"]]
        lamina.save("L4_M", atlas.load()["L4_M"], e["lines"], labels, "обведено человеком", e["virtual"], extra={"author": "проверка"})
        assert "VIII" not in {r["name"] for r in regions.load("L4_M")}
        assert json.loads((tmp_path / "atlas_edits" / "L4_M.json").read_text(encoding="utf-8"))["author"] == "проверка"
    with paths.use_workspace(paths.init_workspace(tmp_path / "other")):
        assert "VIII" in {r["name"] for r in regions.load("L4_M")}
    assert (paths.RESOURCES / "atlas" / "regions" / "L4_M.geojson").read_bytes() == before
