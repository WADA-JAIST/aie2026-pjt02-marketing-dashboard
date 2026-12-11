import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from mkdash import metrics, sample, schema  # noqa: E402


@pytest.fixture(scope="session")
def cfg():
    return schema.load_config()


@pytest.fixture(scope="session")
def dfs(cfg, tmp_path_factory):
    """合成サンプルを CSV に書き出し、取り込み処理を通した表（提供データと同じ経路）。"""
    d = tmp_path_factory.mktemp("sample")
    sample.write_csv(sample.generate(seed=7), d)
    res = schema.load_all(d, cfg)
    assert all(r.ok for r in res.values())
    return {k: v.df for k, v in res.items()}


@pytest.fixture(scope="session")
def model(dfs, cfg):
    return metrics.build_model(dfs, cfg)
