import asyncio

from win_agent import powershell as P


def test_set_backend_used_by_run_command():
    seen = []

    def fake(command, shell, timeout):
        seen.append((command, shell, timeout))
        return P.CommandResult(command, 0, "OUT", "ERR")

    P.set_backend(fake)
    try:
        r = asyncio.run(P.run_command("Get-Thing", "powershell", 7))
        assert r.ok is True
        assert r.stdout == "OUT" and r.stderr == "ERR"
        assert seen[0] == ("Get-Thing", "powershell", 7)
    finally:
        P.set_backend(None)


def test_run_ps_uses_powershell_shell():
    seen = []

    def fake(command, shell, timeout):
        seen.append(shell)
        return P.CommandResult(command, 0, "", "")

    P.set_backend(fake)
    try:
        asyncio.run(P.run_ps("Write-Output hi"))
        assert seen[0] == "powershell"
    finally:
        P.set_backend(None)


def test_build_argv_powershell_and_cmd():
    ps = P._build_argv("Get-X", "powershell")
    assert "-NoProfile" in ps
    # a76b177: the command rides the last element behind the UTF-8 wrapper
    assert "Get-X" in ps[-1]
    cmd = P._build_argv("dir", "cmd")
    assert cmd[0] in ("cmd.exe", "cmd") and "/C" in cmd


def test_demo_backend_matches_and_falls_back():
    db = P.DemoBackend()
    hit = db("Get-CimInstance Win32_OperatingSystem | ...", "powershell", 5)
    assert hit.ok and "DESKTOP-ABC123" in hit.stdout

    miss = db("Get-SomethingUnmatched", "powershell", 5)
    assert miss.ok and miss.stdout == ""


def test_demo_backend_bugcheck():
    db = P.DemoBackend()
    r = db("Get-WinEvent ... Microsoft-Windows-WER-SystemErrorReporting ...", "powershell", 5)
    assert r.ok
    assert "0x000000D1" in r.stdout
