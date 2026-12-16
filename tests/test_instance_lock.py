"""One bot per account (instance_lock.py)."""

import pytest

import instance_lock


def test_second_holder_is_refused_and_named(tmp_path):
    import os
    path = tmp_path / "bot.lock"
    first = instance_lock.acquire(path)
    try:
        with pytest.raises(instance_lock.AlreadyRunning) as e:
            instance_lock.acquire(path)
        assert str(os.getpid()) in str(e.value)
    finally:
        instance_lock.release(first)


def test_lock_is_free_again_after_release(tmp_path):
    path = tmp_path / "bot.lock"
    instance_lock.release(instance_lock.acquire(path))
    instance_lock.release(instance_lock.acquire(path))


def test_a_leftover_lock_file_does_not_block_a_restart(tmp_path):
    path = tmp_path / "bot.lock"
    path.write_text(" 99999", encoding="utf-8")      # file from a crashed bot, no process holds it
    instance_lock.release(instance_lock.acquire(path))
