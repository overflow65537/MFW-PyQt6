from pathlib import Path
import sys

import pytest

from app.core.model import CoreError
from app.core.runner import agents


def test_worker_uses_source_entry_and_forwards_script_args(tmp_path, monkeypatch):
    monkeypatch.setattr(agents, "is_packed", lambda: False)
    folder = tmp_path / "agent"
    folder.mkdir()
    entry = folder / "main.py"
    entry.touch()
    spec = {
        "embedded": True,
        "child_exec": "python",
        "child_args": ["-u", "{PROJECT_DIR}/agent/main.py", "a b", "--yes"],
    }
    cmd = agents.agent_command(spec, tmp_path, "socket", None)
    assert cmd[0] == sys.executable
    assert Path(cmd[1]).is_file() and Path(cmd[1]).name == "main.py"
    assert cmd[2:] == ["--agent-worker", str(entry), "a b", "--yes", "socket"]
    assert agents.agent_command(spec, tmp_path, "socket", False) == [
        "python",
        "-u",
        str(tmp_path) + "/agent/main.py",
        "a b",
        "--yes",
        "socket",
    ]


def test_packed_worker_uses_real_exe_and_default_script(tmp_path, monkeypatch):
    binary = tmp_path / "MFW.exe"
    binary.touch()
    entry = tmp_path / "agent" / "main.py"
    entry.parent.mkdir()
    entry.touch()
    monkeypatch.setattr(agents, "is_packed", lambda: True)
    monkeypatch.setattr(agents, "resolve_install_anchor", lambda: binary)
    cmd = agents.agent_command({"child_exec": "python"}, tmp_path, "id", True)
    assert cmd == [str(binary), "--agent-worker", str(entry), "id"]


@pytest.mark.parametrize(
    "args,code",
    [
        (["-m", "package"], "UNSUPPORTED_AGENT_FLAGS"),
        (["-c", "print(1)"], "UNSUPPORTED_AGENT_FLAGS"),
        (["missing.py"], "AGENT_ENTRY_MISSING"),
    ],
)
def test_unsupported_launch_is_diagnostic(tmp_path, args, code):
    with pytest.raises(CoreError) as exc:
        agents.agent_command({"child_args": args}, tmp_path, "id", True)
    assert exc.value.code == code


def test_explicit_identifier_is_reserved_until_group_close(monkeypatch):
    monkeypatch.setattr(agents, "AgentClient", lambda identifier: identifier)
    a, b = agents.AgentGroup(print), agents.AgentGroup(print)
    spec = {"identifier": "mfw-tests"}
    try:
        assert a._client(spec) == "mfw-tests"
        with pytest.raises(CoreError) as conflict:
            b._client(spec)
        assert conflict.value.code == "AGENT_IDENTIFIER_BUSY"
        a.close()
        assert b._client(spec) == "mfw-tests"
    finally:
        a.close()
        b.close()


@pytest.mark.parametrize(
    "override,expected", [(None, 4000), (0, 4000), (-1, None), (1, 1000)]
)
def test_timeout_override(override, expected):
    assert agents.timeout_ms({"timeout": "4"}, override) == expected
