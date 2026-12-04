import pytest

from nmd.security import (LoginLimiter, PasswordTooWeak, create_token, decode_token,
                          hash_password, verify_password)

SECRET = "x" * 40


def test_hash_and_verify():
    stored = hash_password("correct horse battery")
    assert stored.startswith("scrypt$")
    assert verify_password("correct horse battery", stored)
    assert not verify_password("wrong password!!", stored)


def test_hashes_are_salted():
    assert hash_password("same password 123") != hash_password("same password 123")


def test_weak_password_rejected():
    with pytest.raises(PasswordTooWeak):
        hash_password("short")


def test_verify_rejects_garbage_hash():
    assert not verify_password("anything", "not-a-hash")
    assert not verify_password("anything", "md5$1$2$3$4$5")


def test_token_roundtrip():
    token = create_token("alice", SECRET, minutes=5)
    assert decode_token(token, SECRET) == "alice"


def test_token_wrong_secret():
    token = create_token("alice", SECRET, minutes=5)
    assert decode_token(token, "y" * 40) is None


def test_token_expired():
    token = create_token("alice", SECRET, minutes=1, now=1_000_000)
    assert decode_token(token, SECRET) is None


def test_token_garbage():
    assert decode_token("abc.def.ghi", SECRET) is None


def test_limiter_locks_after_five_failures_and_unlocks():
    limiter = LoginLimiter(max_failures=5, window=300)
    for i in range(4):
        limiter.record_failure("k", now=100 + i)
    assert not limiter.is_locked("k", now=110)
    limiter.record_failure("k", now=105)
    assert limiter.is_locked("k", now=110)
    assert not limiter.is_locked("k", now=100 + 400)  # window passed


def test_limiter_is_per_key_and_resettable():
    limiter = LoginLimiter(max_failures=2, window=300)
    limiter.record_failure("a", now=1)
    limiter.record_failure("a", now=2)
    assert limiter.is_locked("a", now=3)
    assert not limiter.is_locked("b", now=3)
    limiter.reset("a")
    assert not limiter.is_locked("a", now=3)


def test_limiter_memory_is_bounded():
    """Many different usernames must not grow the limiter without limit."""
    limiter = LoginLimiter(max_failures=1, window=300, max_keys=3)
    for i in range(10):
        limiter.record_failure(f"user{i}", now=1)
    assert len(limiter._failures) <= 3
    assert limiter.is_locked("user9", now=2)      # newest keys are kept
    assert not limiter.is_locked("user0", now=2)  # oldest keys were dropped
