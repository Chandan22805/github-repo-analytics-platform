import logging
import os
import sys
from datetime import date

import pytest

sys.path.insert(0, os.path.abspath("src"))
from transform import ETLBatch
from validate import DataQualityError, validate

TODAY = date(2026, 1, 1)
YESTERDAY = date(2025, 12, 31)


def good_repo_snaps(n=5):
    return [(i, TODAY, 100, 10, 1) for i in range(n)]


def good_lang_snaps(n=5):
    return [(i, TODAY, "Python", 1000) for i in range(n)]


def make_batch(repo_snaps=None, lang_snaps=None):
    return ETLBatch(
        repo_snapshots=repo_snaps if repo_snaps is not None else good_repo_snaps(),
        language_snapshots_raw=lang_snaps if lang_snaps is not None else good_lang_snaps(),
        companies_to_insert={},
        repos_to_insert={},
        languages=set(),
        changed_repo_ids=set(),
        last_run={},
        language_snapshots=[],
    )


def repo_metrics(n=5):
    return {i: (100, 10, 1) for i in range(n)}


def lang_metrics(n=5):
    return {i: {1: 1000} for i in range(n)}


def run(batch=None, extra_repo=(), extra_lang=(), lm=None, rm=None):
    return validate(
        batch or make_batch(),
        list(extra_repo),
        list(extra_lang),
        lm if lm is not None else lang_metrics(),
        rm if rm is not None else repo_metrics(),
        TODAY,
    )


def test_good_input_passes():
    run()


def test_wrong_date_on_repo_snapshot_raises():
    snaps = good_repo_snaps()
    snaps[0] = (0, YESTERDAY, 100, 10, 1)
    with pytest.raises(DataQualityError, match="date does not match"):
        run(make_batch(repo_snaps=snaps))


def test_wrong_date_on_language_snapshot_raises():
    snaps = good_lang_snaps()
    snaps[0] = (0, YESTERDAY, "Python", 1000)
    with pytest.raises(DataQualityError, match="date does not match"):
        run(make_batch(lang_snaps=snaps))


@pytest.mark.parametrize("bad", [
    (0, TODAY, -1, 10, 1),
    (0, TODAY, 100, -1, 1),
    (0, TODAY, 100, 10, -1),
])
def test_negative_repo_stats_raise(bad):
    snaps = good_repo_snaps()
    snaps[0] = bad
    with pytest.raises(DataQualityError, match="Negative stats"):
        run(make_batch(repo_snaps=snaps))


def test_negative_bytes_raise():
    snaps = good_lang_snaps()
    snaps[0] = (0, TODAY, "Python", -5)
    with pytest.raises(DataQualityError, match="bytes is negative"):
        run(make_batch(lang_snaps=snaps))


def test_fewer_snapshots_than_known_repos_raises():
    with pytest.raises(DataQualityError, match="less count of repo snapshots"):
        run(rm=repo_metrics(6))


def test_low_repo_snapshot_count_raises():
    with pytest.raises(DataQualityError, match="low repo snapshot count"):
        run(make_batch(repo_snaps=good_repo_snaps(4)), rm={})


def test_low_language_snapshot_count_raises():
    with pytest.raises(DataQualityError, match="low language snapshot count"):
        run(make_batch(lang_snaps=good_lang_snaps(4)), lm={})


def test_carried_forward_rows_count_toward_minimums():
    batch = make_batch(repo_snaps=good_repo_snaps(2), lang_snaps=good_lang_snaps(2))
    run(
        batch,
        extra_repo=[(i, TODAY, 100, 10, 1) for i in range(2, 5)],
        extra_lang=[(i, TODAY, 1, 1000) for i in range(2, 5)],
    )


def test_language_row_drop_only_warns(caplog):
    with caplog.at_level(logging.WARNING):
        run(lm={i: {1: 1, 2: 1, 3: 1} for i in range(5)})
    assert "less count of language snapshots" in caplog.text


def test_multiple_problems_reported_together():
    snaps = good_repo_snaps()
    snaps[0] = (0, YESTERDAY, -1, 10, 1)
    with pytest.raises(DataQualityError) as exc:
        run(make_batch(repo_snaps=snaps))
    assert "date does not match" in str(exc.value)
    assert "Negative stats" in str(exc.value)


def test_errors_do_not_leak_between_calls():
    snaps = good_repo_snaps()
    snaps[0] = (0, YESTERDAY, 100, 10, 1)
    with pytest.raises(DataQualityError):
        run(make_batch(repo_snaps=snaps))
    run()  # a clean run after a failed one must not raise


def test_big_star_jump_warns_but_does_not_raise(caplog):
    snaps = good_repo_snaps()
    snaps[0] = (0, TODAY, 200, 10, 1)  # 100 -> 200 stars
    with caplog.at_level(logging.WARNING):
        run(make_batch(repo_snaps=snaps))
    assert "changed >50%" in caplog.text


def test_small_star_change_does_not_warn(caplog):
    snaps = good_repo_snaps()
    snaps[0] = (0, TODAY, 110, 10, 1)
    with caplog.at_level(logging.WARNING):
        run(make_batch(repo_snaps=snaps))
    assert "changed >50%" not in caplog.text


def test_new_repo_missing_from_metrics_does_not_crash():
    snaps = good_repo_snaps() + [(99, TODAY, 5, 1, 0)]
    run(make_batch(repo_snaps=snaps))