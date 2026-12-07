"""The TDP demo pack in docs/demo/TDP: every file yields exactly its figures."""

import pytest

from app.services.extract import extract_text
from app.services.metric_extraction import extract_metrics
from scripts.make_demo_tdp import FILES, FY2025, OUT, build


@pytest.fixture(scope="module", autouse=True)
def fresh_files(tmp_path_factory):
    # Build into a temp folder, so the test checks the generator as it is
    # now, then also check the committed copies match what it states.
    return build(tmp_path_factory.mktemp("tdp"))


@pytest.mark.parametrize("name", list(FILES))
def test_each_file_extracts_exactly_its_figures(name, fresh_files):
    path = next(p for p in fresh_files if p.name == name)
    text, err = extract_text(path.read_bytes(), name, None)
    assert err is None
    assert extract_metrics(text)["values"] == pytest.approx(FILES[name])


@pytest.mark.parametrize("name", list(FILES))
def test_committed_copy_extracts_the_same(name):
    path = OUT / name
    text, _ = extract_text(path.read_bytes(), name, None)
    assert extract_metrics(text)["values"] == pytest.approx(FILES[name])


def test_fy2025_files_together_cover_every_metric():
    from app.services.calculator import find_gaps

    assert find_gaps(FY2025) == []
