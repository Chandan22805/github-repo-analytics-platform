import logging
import os
import sys
from datetime import date

import pytest

sys.path.insert(0, os.path.abspath("src"))
from transform import ETLBatch, carry_forward, transform

TODAY = date(2026, 1, 1)


def make_repo(**overrides):
    repo = {
        "id": 1000,
        "owner": {"id": 12345, "login": "anthropic"},
        "name": "test-repo",
        "full_name": "anthropic/test-repo",
        "language": "Python",
        "created_at": "2024-01-01",
        "updated_at": "2024-01-02",
        "stargazers_count": 100,
        "forks_count": 50,
        "open_issues_count": 10,
        "languages": {"Python": 5000},
    }
    repo.update(overrides)
    return repo


def make_batch(changed_ids=()):
    return ETLBatch(
        repo_snapshots=[],
        language_snapshots_raw=[],
        companies_to_insert={},
        repos_to_insert={},
        languages=set(),
        changed_repo_ids=set(changed_ids),
        last_run={},
        language_snapshots=[],
    )


# ---------------------------------------------------------------- transform
def test_transform_single_repo_builds_every_output():
    batch = transform([make_repo()], ["anthropic"], TODAY)

    assert batch.companies_to_insert == {12345: "anthropic"}
    assert batch.repos_to_insert == {
        1000: (1000, 12345, "test-repo", "anthropic/test-repo",
               "Python", "2024-01-01", "2024-01-02")
    }
    assert batch.repo_snapshots == [(1000, TODAY, 100, 50, 10)]
    assert batch.language_snapshots_raw == [(1000, TODAY, "Python", 5000)]
    assert batch.languages == {"Python"}
    assert batch.changed_repo_ids == {1000}
    assert batch.last_run == {"anthropic": TODAY}


def test_transform_returns_etl_batch():
    assert isinstance(transform([], [], TODAY), ETLBatch)


def test_transform_leaves_resolved_language_snapshots_empty():
    batch = transform([make_repo()], ["anthropic"], TODAY)
    assert batch.language_snapshots == []


def test_transform_multiple_repos_across_two_companies():
    repos = [
        make_repo(),
        make_repo(id=2000, name="other", full_name="google/other",
                  owner={"id": 67890, "login": "google"}),
    ]
    batch = transform(repos, ["anthropic", "google"], TODAY)

    assert batch.companies_to_insert == {12345: "anthropic", 67890: "google"}
    assert set(batch.repos_to_insert) == {1000, 2000}
    assert len(batch.repo_snapshots) == 2
    assert batch.changed_repo_ids == {1000, 2000}


def test_transform_shared_language_deduplicated_but_rows_per_repo():
    repos = [
        make_repo(languages={"Python": 100}),
        make_repo(id=2000, name="r2", full_name="anthropic/r2",
                  languages={"Python": 200, "Go": 50}),
    ]
    batch = transform(repos, ["anthropic"], TODAY)

    assert batch.languages == {"Python", "Go"}
    assert len(batch.language_snapshots_raw) == 3


def test_transform_skips_repo_with_no_id(caplog):
    with caplog.at_level(logging.WARNING):
        batch = transform([make_repo(id=None)], ["anthropic"], TODAY)

    assert "missing ID" in caplog.text
    assert batch.repo_snapshots == []
    assert batch.repos_to_insert == {}
    assert batch.changed_repo_ids == set()


def test_transform_skips_repo_with_no_owner(caplog):
    repo = make_repo()
    del repo["owner"]
    with caplog.at_level(logging.WARNING):
        batch = transform([repo], ["anthropic"], TODAY)

    assert "missing owner" in caplog.text
    assert batch.repo_snapshots == []
    assert batch.companies_to_insert == {}
    assert batch.changed_repo_ids == set()


def test_transform_continues_past_a_bad_repo():
    repos = [make_repo(id=None), make_repo(id=2000, name="good", full_name="anthropic/good")]
    batch = transform(repos, ["anthropic"], TODAY)

    assert batch.changed_repo_ids == {2000}
    assert len(batch.repo_snapshots) == 1


@pytest.mark.parametrize("languages", [None, {}])
def test_transform_repo_without_languages_still_gets_repo_snapshot(languages):
    batch = transform([make_repo(languages=languages)], ["anthropic"], TODAY)

    assert batch.repo_snapshots == [(1000, TODAY, 100, 50, 10)]
    assert batch.changed_repo_ids == {1000}
    assert batch.language_snapshots_raw == []
    assert batch.languages == set()


def test_transform_empty_repos_returns_empty_collections():
    batch = transform([], ["anthropic"], TODAY)

    assert batch.repo_snapshots == []
    assert batch.language_snapshots_raw == []
    assert batch.language_snapshots == []
    assert batch.companies_to_insert == {}
    assert batch.repos_to_insert == {}
    assert batch.languages == set()
    assert batch.changed_repo_ids == set()


def test_transform_last_run_includes_companies_with_no_repos():
    batch = transform([make_repo()], ["anthropic", "google"], TODAY)
    assert batch.last_run == {"anthropic": TODAY, "google": TODAY}


def test_transform_last_run_empty_when_no_companies():
    assert transform([], [], TODAY).last_run == {}


def test_transform_stamps_given_date_everywhere():
    batch = transform([make_repo()], ["anthropic"], TODAY)
    assert all(s[1] == TODAY for s in batch.repo_snapshots)
    assert all(s[1] == TODAY for s in batch.language_snapshots_raw)


# ------------------------------------------------------------ carry_forward
REPO_METRICS = {1: (10, 2, 3), 2: (20, 4, 5)}
LANG_METRICS = {1: {1: 100, 2: 200}, 2: {1: 50}}


def test_carry_forward_unchanged_repo_inherits_old_numbers():
    repo_rows, _ = carry_forward(make_batch(changed_ids={2}), REPO_METRICS, LANG_METRICS, TODAY)
    assert repo_rows == [(1, TODAY, 10, 2, 3)]


def test_carry_forward_skips_changed_repos():
    repo_rows, lang_rows = carry_forward(make_batch(changed_ids={1, 2}), REPO_METRICS, LANG_METRICS, TODAY)
    assert repo_rows == []
    assert lang_rows == []


def test_carry_forward_languages_one_row_per_language():
    _, lang_rows = carry_forward(make_batch(changed_ids={2}), REPO_METRICS, LANG_METRICS, TODAY)
    assert sorted(lang_rows) == [(1, TODAY, 1, 100), (1, TODAY, 2, 200)]


def test_carry_forward_nothing_changed_carries_everything():
    repo_rows, lang_rows = carry_forward(make_batch(), REPO_METRICS, LANG_METRICS, TODAY)
    assert len(repo_rows) == 2
    assert len(lang_rows) == 3


def test_carry_forward_empty_metrics():
    assert carry_forward(make_batch(), {}, {}, TODAY) == ([], [])