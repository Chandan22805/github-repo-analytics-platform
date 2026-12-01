import os
import sys
from contextlib import ExitStack
from datetime import date
from unittest.mock import MagicMock, patch

import pytest

sys.path.insert(0, os.path.abspath("src"))
from load import load
from transform import ETLBatch

TODAY = date(2026, 1, 1)

DB_FUNCTIONS = [
    "bulk_insert_companies",
    "bulk_insert_repos",
    "bulk_insert_languages",
    "get_all_languages",
    "bulk_insert_snapshots",
    "bulk_insert_language_snapshots",
    "update_last_run",
]


def make_batch(**overrides):
    fields = dict(
        repo_snapshots=[(1000, TODAY, 100, 50, 10)],
        language_snapshots_raw=[
            (1000, TODAY, "Python", 5000),
            (1000, TODAY, "Go", 300),
        ],
        companies_to_insert={12345: "anthropic"},
        repos_to_insert={
            1000: (1000, 12345, "test-repo", "anthropic/test-repo",
                   "Python", "2024-01-01", "2024-01-02")
        },
        languages={"Python", "Go"},
        changed_repo_ids={1000},
        last_run={"anthropic": TODAY},
        language_snapshots=[],
    )
    fields.update(overrides)
    return ETLBatch(**fields)


@pytest.fixture
def db():
    """Patch every db function as imported into load.py."""
    with ExitStack() as stack:
        mocks = {name: stack.enter_context(patch(f"load.{name}")) for name in DB_FUNCTIONS}
        mocks["get_all_languages"].return_value = {"Python": 1, "Go": 2}
        yield mocks


EXTRA_REPO = [(2000, TODAY, 20, 4, 5)]
EXTRA_LANG = [(2000, TODAY, 1, 777)]


def test_load_calls_db_functions_in_order(mock_conn, db):
    manager = MagicMock()
    for name, mock in db.items():
        manager.attach_mock(mock, name)

    load(mock_conn, make_batch(), EXTRA_REPO, EXTRA_LANG)

    assert [c[0] for c in manager.mock_calls] == [
        "bulk_insert_companies",
        "bulk_insert_repos",
        "bulk_insert_languages",
        "get_all_languages",
        "bulk_insert_snapshots",
        "bulk_insert_language_snapshots",
        "update_last_run",
    ]


def test_load_passes_batch_dimensions_to_inserts(mock_conn, db):
    batch = make_batch()
    load(mock_conn, batch, [], [])

    db["bulk_insert_companies"].assert_called_once_with(mock_conn, batch.companies_to_insert)
    db["bulk_insert_repos"].assert_called_once_with(mock_conn, batch.repos_to_insert)
    db["bulk_insert_languages"].assert_called_once_with(mock_conn, batch.languages)


def test_load_converts_language_names_to_ids(mock_conn, db):
    load(mock_conn, make_batch(), [], [])

    rows = db["bulk_insert_language_snapshots"].call_args.args[1]
    assert sorted(rows) == [
        (1000, TODAY, 1, 5000),   # Python -> 1
        (1000, TODAY, 2, 300),    # Go -> 2
    ]


def test_load_combines_batch_and_carried_forward_repo_snapshots(mock_conn, db):
    batch = make_batch()
    load(mock_conn, batch, EXTRA_REPO, [])

    rows = db["bulk_insert_snapshots"].call_args.args[1]
    assert sorted(rows) == sorted(batch.repo_snapshots + EXTRA_REPO)


def test_load_combines_converted_and_carried_forward_language_snapshots(mock_conn, db):
    load(mock_conn, make_batch(), [], EXTRA_LANG)

    rows = db["bulk_insert_language_snapshots"].call_args.args[1]
    assert sorted(rows) == sorted([
        (1000, TODAY, 1, 5000),
        (1000, TODAY, 2, 300),
        (2000, TODAY, 1, 777),    # extra rows already have ids and pass through untouched
    ])


def test_load_updates_last_run_with_batch_value(mock_conn, db):
    batch = make_batch()
    load(mock_conn, batch, [], [])

    db["update_last_run"].assert_called_once_with(mock_conn, batch.last_run)


def test_load_uses_the_given_connection_everywhere(mock_conn, db):
    load(mock_conn, make_batch(), EXTRA_REPO, EXTRA_LANG)

    for name, mock in db.items():
        assert mock.call_args.args[0] is mock_conn, name


def test_load_does_not_commit_or_close(mock_conn, db):
    load(mock_conn, make_batch(), EXTRA_REPO, EXTRA_LANG)

    mock_conn.commit.assert_not_called()
    mock_conn.close.assert_not_called()


def test_load_with_empty_batch_passes_empty_collections(mock_conn, db):
    batch = make_batch(
        repo_snapshots=[],
        language_snapshots_raw=[],
        companies_to_insert={},
        repos_to_insert={},
        languages=set(),
        last_run={},
    )
    load(mock_conn, batch, [], [])

    db["bulk_insert_companies"].assert_called_once_with(mock_conn, {})
    db["bulk_insert_snapshots"].assert_called_once_with(mock_conn, [])
    db["bulk_insert_language_snapshots"].assert_called_once_with(mock_conn, [])


def test_load_stops_when_an_insert_fails(mock_conn, db):
    db["bulk_insert_repos"].side_effect = Exception("db down")

    with pytest.raises(Exception, match="db down"):
        load(mock_conn, make_batch(), [], [])

    db["bulk_insert_snapshots"].assert_not_called()
    db["update_last_run"].assert_not_called()


def test_load_unknown_language_name_raises(mock_conn, db):
    db["get_all_languages"].return_value = {"Python": 1}   # "Go" missing from mapping

    with pytest.raises(KeyError):
        load(mock_conn, make_batch(), [], [])

    db["bulk_insert_language_snapshots"].assert_not_called()