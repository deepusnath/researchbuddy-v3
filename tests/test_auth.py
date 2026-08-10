from app.auth import hash_password, verify_password

def test_password_round_trip():
    h=hash_password('very-secure-password')
    assert verify_password('very-secure-password',h)
    assert not verify_password('wrong-password',h)
