import os
import sys
from contextlib import ExitStack
from datetime import date
from unittest.mock import MagicMock, patch

import pytest

sys.path.insert(0, os.path.abspath("src"))
from main import run_pipeline
from validate import DataQualityError

PATCHED = [
    "get_connection",
    "GitHubClient",
    "get_latest_repo_metrics",
    "get_latest_language_metrics",
    "get_all_companies",
    "get_last_run",
    "extract",
    "transform",
    "carry_forward",
    "load",
    "validate",
    "export_to_s3",
    "clean_up_db",
]

LAST_RUN = {"anthropic": date(2026, 1, 1)}
REPO_METRICS = {1: (10, 2, 3)}
LANG_METRICS = {1: {1: 100}}
RAW_REPOS = [{"id": 1}]
EXTRA_REPO = [(2, date(2026, 1, 2), 1, 1, 1)]
EXTRA_LANG = [(2, date(2026, 1, 2), 1, 5)]


@pytest.fixture
def env():
    conn1, conn2 = MagicMock(name="phase1_conn"), MagicMock(name="phase2_conn")
    batch = MagicMock(name="batch")

    with ExitStack() as stack:
        m = {name: stack.enter_context(patch(f"main.{name}")) for name in PATCHED}

        m["get_connection"].side_effect = [conn1, conn2]
        m["get_all_companies"].return_value = ["anthropic"]
        m["get_last_run"].return_value = LAST_RUN
        m["get_latest_repo_metrics"].return_value = REPO_METRICS
        m["get_latest_language_metrics"].return_value = LANG_METRICS
        m["extract"].return_value = RAW_REPOS
        m["transform"].return_value = batch
        m["carry_forward"].return_value = (EXTRA_REPO, EXTRA_LANG)

        m["conn1"], m["conn2"], m["batch"] = conn1, conn2, batch
        m["client"] = m["GitHubClient"].return_value
        yield m


# ------------------------------------------------------------- happy path
def test_success_commits_once_and_never_rolls_back(env):
    run_pipeline()

    env["conn2"].commit.assert_called_once()
    env["conn2"].rollback.assert_not_called()


def test_success_closes_both_connections(env):
    run_pipeline()

    env["conn1"].close.assert_called_once()
    env["conn2"].close.assert_called_once()


def test_phase_two_steps_run_in_order(env):
    calls = []
    for name in ("load", "validate", "export_to_s3", "clean_up_db"):
        env[name].side_effect = lambda *a, _n=name, **k: calls.append(_n)
    env["conn2"].commit.side_effect = lambda: calls.append("commit")

    run_pipeline()

    assert calls == ["load", "validate", "export_to_s3", "clean_up_db", "commit"]


def test_data_flows_between_steps(env):
    run_pipeline()
    today = date.today()

    env["GitHubClient"].assert_called_once_with()
    env["extract"].assert_called_once_with(env["client"], ["anthropic"], LAST_RUN)
    env["transform"].assert_called_once_with(RAW_REPOS, ["anthropic"], today)
    env["carry_forward"].assert_called_once_with(env["batch"], REPO_METRICS, LANG_METRICS, today)
    env["load"].assert_called_once_with(env["conn2"], env["batch"], EXTRA_REPO, EXTRA_LANG)
    env["validate"].assert_called_once_with(
        env["batch"], EXTRA_REPO, EXTRA_LANG, LANG_METRICS, REPO_METRICS, today
    )
    env["export_to_s3"].assert_called_once_with(env["conn2"])
    env["clean_up_db"].assert_called_once_with(env["conn2"])


# ------------------------------------------------------------- connections
def test_phase_one_connection_is_closed_before_extract_runs(env):
    def check_closed(*args, **kwargs):
        env["conn1"].close.assert_called_once()
        return RAW_REPOS

    env["extract"].side_effect = check_closed

    run_pipeline()

    env["extract"].assert_called_once()


def test_phase_one_connection_closed_even_if_a_read_fails(env):
    env["get_last_run"].side_effect = RuntimeError("db read failed")

    with pytest.raises(RuntimeError, match="db read failed"):
        run_pipeline()

    env["conn1"].close.assert_called_once()
    env["extract"].assert_not_called()


# ------------------------------------------------------------- companies
def test_tracked_companies_used_when_no_usernames_given(env):
    run_pipeline()

    assert env["extract"].call_args.args[1] == ["anthropic"]


def test_usernames_are_added_to_tracked_companies(env):
    run_pipeline(["google"])

    assert env["extract"].call_args.args[1] == ["anthropic", "google"]


def test_username_already_tracked_is_not_duplicated(env):
    run_pipeline(["anthropic"])

    assert env["extract"].call_args.args[1] == ["anthropic"]


# ------------------------------------------------------------- failures
def test_extract_failure_propagates_original_error(env):
    env["extract"].side_effect = RuntimeError("github down")

    with pytest.raises(RuntimeError, match="github down"):
        run_pipeline()

    # Phase II connection was never opened, so the handler must not touch it.
    assert env["get_connection"].call_count == 1
    env["load"].assert_not_called()


def test_load_failure_rolls_back_and_stops(env):
    env["load"].side_effect = RuntimeError("insert failed")

    with pytest.raises(RuntimeError, match="insert failed"):
        run_pipeline()

    env["validate"].assert_not_called()
    env["export_to_s3"].assert_not_called()
    env["conn2"].commit.assert_not_called()
    env["conn2"].rollback.assert_called_once()
    env["conn2"].close.assert_called_once()


def test_validation_failure_blocks_archive_cleanup_and_commit(env):
    env["validate"].side_effect = DataQualityError("bad data")

    with pytest.raises(DataQualityError, match="bad data"):
        run_pipeline()

    env["export_to_s3"].assert_not_called()
    env["clean_up_db"].assert_not_called()
    env["conn2"].commit.assert_not_called()
    env["conn2"].rollback.assert_called_once()
    env["conn2"].close.assert_called_once()


def test_export_failure_blocks_cleanup_and_commit(env):
    env["export_to_s3"].side_effect = Exception("s3 down")

    with pytest.raises(Exception, match="s3 down"):
        run_pipeline()

    env["clean_up_db"].assert_not_called()
    env["conn2"].commit.assert_not_called()
    env["conn2"].rollback.assert_called_once()


def test_cleanup_failure_prevents_commit(env):
    env["clean_up_db"].side_effect = Exception("delete failed")

    with pytest.raises(Exception, match="delete failed"):
        run_pipeline()

    env["conn2"].commit.assert_not_called()
    env["conn2"].rollback.assert_called_once()