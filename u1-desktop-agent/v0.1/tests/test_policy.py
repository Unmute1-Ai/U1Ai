import pytest
from u1_desktop_agent.policy import Policy

def test_url_requires_http_scheme():
    p=Policy()
    with pytest.raises(ValueError): p.propose({"kind":"open_url","url":"javascript:alert(1)"})

def test_embedded_credentials_rejected():
    p=Policy()
    with pytest.raises(ValueError): p.propose({"kind":"open_url","url":"https://user:pass@example.com"})

def test_allowed_action_requires_single_use_approval():
    p=Policy(); pending=p.propose({"kind":"press_key","key":"tab"})
    assert p.consume(pending.token)=={"kind":"press_key","key":"tab"}
    with pytest.raises(PermissionError): p.consume(pending.token)

def test_submit_keys_are_not_allowed():
    p=Policy()
    for key in ["enter","return","delete","backspace"]:
        with pytest.raises(ValueError): p.propose({"kind":"press_key","key":key})

def test_pause_invalidates_pending_approval():
    p=Policy(); pending=p.propose({"kind":"press_key","key":"escape"})
    p.paused=True
    with pytest.raises(PermissionError): p.consume(pending.token)

def test_text_length_is_bounded():
    p=Policy()
    with pytest.raises(ValueError): p.propose({"kind":"type_text","text":"x"*2001})
