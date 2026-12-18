from u1_desktop_agent.executor import desktop_adapter_status

def test_platform_status_is_descriptive():
    status = desktop_adapter_status()
    assert "platform" in status
    assert "input_adapter_installed" in status
    assert "input_supported" in status
    assert isinstance(status["note"], str)
