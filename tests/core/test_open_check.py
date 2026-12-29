import hashlib

from tools.check_open import laboratory_pictures


def test_published_resources_in_old_source_copies(tmp_path):
    name = "spinalatlas/resources/atlas/plates/example.jpg"
    known = hashlib.sha256(b"published").hexdigest()
    release = tmp_path / "tmp/release-1/quality"
    copies = [release / part / name for part in ("sealed/base", "candidates/test/src")]
    for copy in copies:
        copy.parent.mkdir(parents=True)
        copy.write_bytes(b"published")
    assert laboratory_pictures(tmp_path, {}) == {known}
    assert not laboratory_pictures(tmp_path, {name: known})
    history = tmp_path / "ClaudeHistory/old/images"
    history.mkdir(parents=True)
    (history / f"001_{known[:12]}.jpg").write_bytes(b"published")
    assert not laboratory_pictures(tmp_path, {name: known})
    assert laboratory_pictures(tmp_path, {}) == {known}
    copies[0].write_bytes(b"unknown")
    changed = hashlib.sha256(b"unknown").hexdigest()
    assert laboratory_pictures(tmp_path, {name: known}) == {changed}
    (tmp_path / "separate.jpg").write_bytes(b"published")
    assert laboratory_pictures(tmp_path, {name: known}) == {changed, known}


def test_matrix_copies_must_match_published_bytes_and_package_path(tmp_path):
    name = "spinalatlas/courses/illustrations/map.jpg"
    known = hashlib.sha256(b"published").hexdigest()
    published = {name: known}
    for folder in ("matrix/313-sdist", "release/matrix/310-wheel"):
        copy = tmp_path / "docs" / "audit" / folder / "env/Lib/site-packages" / name
        copy.parent.mkdir(parents=True)
        copy.write_bytes(b"published")
    assert laboratory_pictures(tmp_path, published) == set()
    assert laboratory_pictures(tmp_path, {}) == {known}
    copy.write_bytes(b"unpublished")
    unknown = hashlib.sha256(b"unpublished").hexdigest()
    assert laboratory_pictures(tmp_path, published) == {unknown}
    copy.with_name("other.jpg").write_bytes(b"published")
    assert laboratory_pictures(tmp_path, published) == {known, unknown}
