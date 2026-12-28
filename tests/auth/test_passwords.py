from lighthouse.auth.passwords import hash_password, verify_password


def test_hash_roundtrip():
    h = hash_password("correct horse")
    assert verify_password("correct horse", h)
    assert not verify_password("x", h)


def test_verify_malformed_hash_is_false():
    assert not verify_password("x", "not-a-hash")
