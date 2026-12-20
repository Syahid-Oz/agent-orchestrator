import os
import subprocess
import sys
import tempfile

import pytest

from agent_orchestrator.security.sandbox import docker_available, run_sandboxed

pytestmark = pytest.mark.skipif(not docker_available(), reason="docker not available")


def test_sandbox_basic():
    d = tempfile.mkdtemp()
    res = run_sandboxed(["python", "-c", "print('hello-sandbox')"], project_dir=d, timeout=60)
    assert res["returncode"] == 0
    assert "hello-sandbox" in (res["stdout"] or "")


def test_sandbox_no_network():
    d = tempfile.mkdtemp()
    code = (
        "import socket\n"
        "try:\n"
        "    socket.create_connection(('8.8.8.8', 53), timeout=3)\n"
        "    print('NETWORK_OK')\n"
        "except Exception as e:\n"
        "    print('NETWORK_FAIL:', e)\n"
    )
    res = run_sandboxed(["python", "-c", code], project_dir=d, timeout=30)
    out = (res["stdout"] or "") + (res["stderr"] or "")
    assert "NETWORK_OK" not in out
    assert "NETWORK_FAIL" in out or res["returncode"] != 0


def test_sandbox_no_host_env():
    d = tempfile.mkdtemp()
    secret = "SUPERSECRETVALUE123"
    os.environ["ORCH_SANDBOX_SECRET"] = secret
    try:
        code = "import os\nprint('VAL=' + str(os.environ.get('ORCH_SANDBOX_SECRET')))\n"
        res = run_sandboxed(["python", "-c", code], project_dir=d, timeout=60)
        out = (res["stdout"] or "") + (res["stderr"] or "")
        assert secret not in out
        assert "VAL=None" in out
    finally:
        os.environ.pop("ORCH_SANDBOX_SECRET", None)


def test_sandbox_no_host_file_access():
    tmp = tempfile.mkdtemp()
    project = os.path.join(tmp, "proj")
    os.makedirs(project)
    marker = "HOSTSECRET_MARKER_" + os.path.basename(tmp) + ".txt"
    marker_path = os.path.join(tmp, marker)
    with open(marker_path, "w") as f:
        f.write("secret")
    code = (
        "import os\n"
        "found=False\n"
        "for root,dirs,files in os.walk('/'):\n"
        "    if %r in files:\n"
        "        found=True\n"
        "        break\n"
        "print('FOUND' if found else 'NOTFOUND')\n"
    ) % marker
    res = run_sandboxed(["python", "-c", code], project_dir=project, timeout=120)
    out = (res["stdout"] or "") + (res["stderr"] or "")
    assert "NOTFOUND" in out
    assert "FOUND" not in out.replace("NOTFOUND", "")


def test_sandbox_project_dir_mounted():
    d = tempfile.mkdtemp()
    open(os.path.join(d, "input.txt"), "w").write("data")
    code = "open('/workspace/output.txt','w').write('ok')\nprint('done')\n"
    res = run_sandboxed(["python", "-c", code], project_dir=d, timeout=60)
    assert res["returncode"] == 0
    assert os.path.exists(os.path.join(d, "output.txt"))
    assert open(os.path.join(d, "output.txt")).read() == "ok"


def test_sandbox_read_only_root():
    d = tempfile.mkdtemp()
    code = (
        "try:\n"
        "    open('/etc/sandbox_write_test','w').write('x')\n"
        "    print('WRITE_OK')\n"
        "except Exception as e:\n"
        "    print('WRITE_FAIL:', e)\n"
    )
    res = run_sandboxed(["python", "-c", code], project_dir=d, timeout=60)
    out = (res["stdout"] or "") + (res["stderr"] or "")
    assert "WRITE_OK" not in out


def test_docker_missing_fails_closed(monkeypatch):
    import agent_orchestrator.security.sandbox as sb
    monkeypatch.setattr(sb.shutil, "which", lambda x: None)
    with pytest.raises(sb.SandboxUnavailableError):
        sb.run_sandboxed(["python", "-c", "print('x')"], project_dir=tempfile.mkdtemp(), timeout=10)


def test_read_only_project_mount_blocks_write():
    d = tempfile.mkdtemp()
    code = "try:\n    open('/workspace/out.txt','w').write('x')\n    print('WRITE_OK')\nexcept Exception as e:\n    print('WRITE_FAIL:', e)\n"
    res = run_sandboxed(["python", "-c", code], project_dir=d, timeout=60, read_only_project=True)
    out = (res["stdout"] or "") + (res["stderr"] or "")
    assert "WRITE_OK" not in out
    assert "WRITE_FAIL" in out or res["returncode"] != 0


def test_writable_project_mount_allows_write():
    d = tempfile.mkdtemp()
    code = "open('/workspace/out.txt','w').write('ok')\nprint('done')\n"
    res = run_sandboxed(["python", "-c", code], project_dir=d, timeout=60, read_only_project=False)
    assert res["returncode"] == 0
    assert os.path.exists(os.path.join(d, "out.txt"))


def test_memory_limit_enforced():
    d = tempfile.mkdtemp()
    code = "x = bytearray(1024*1024*1024)\nprint('ALLOC_OK')\n"
    res = run_sandboxed(["python", "-c", code], project_dir=d, timeout=60, memory_limit="64m")
    out = (res["stdout"] or "") + (res["stderr"] or "")
    assert "ALLOC_OK" not in out


def test_pids_limit_enforced():
    d = tempfile.mkdtemp()
    code = (
        "import os\n"
        "pids=[]\n"
        "try:\n"
        "    while True:\n"
        "        pids.append(os.fork())\n"
        "        if pids[-1]==0:\n"
        "            import time\n            time.sleep(10)\n"
        "except Exception as e:\n"
        "    print('FORK_FAIL:', e)\n"
        "print('done')\n"
    )
    res = run_sandboxed(["python", "-c", code], project_dir=d, timeout=30, pids_limit=32)
    out = (res["stdout"] or "") + (res["stderr"] or "")
    assert "FORK_FAIL" in out or res["returncode"] != 0


def test_sandbox_command_includes_hardening_flags(monkeypatch):
    import agent_orchestrator.security.sandbox as sb
    captured = {}

    def fake_run(cmd, **kwargs):
        if "run" in cmd:
            captured["cmd"] = list(cmd)
        class R:
            stdout = "ok" + chr(10)
            stderr = ""
            returncode = 0
        return R()

    monkeypatch.setattr(sb.subprocess, "run", fake_run)
    d = tempfile.mkdtemp()
    sb.run_sandboxed(["python", "-c", "print('x')"], project_dir=d, timeout=10)
    cmd = captured["cmd"]
    assert "--cap-drop" in cmd and "ALL" in cmd
    assert "--security-opt" in cmd and "no-new-privileges" in cmd
    assert "--pids-limit" in cmd
    assert "--cpus" in cmd
    assert "--memory" in cmd
    joined = " ".join(cmd)
    assert "docker.sock" not in joined


def test_sandbox_no_docker_sock_mount(monkeypatch):
    import agent_orchestrator.security.sandbox as sb
    captured = {}

    def fake_run(cmd, **kwargs):
        if "run" in cmd:
            captured["cmd"] = list(cmd)
        class R:
            stdout = "ok" + chr(10)
            stderr = ""
            returncode = 0
        return R()

    monkeypatch.setattr(sb.subprocess, "run", fake_run)
    d = tempfile.mkdtemp()
    sb.run_sandboxed(["python", "-c", "print('x')"], project_dir=d, timeout=10)
    cmd = captured["cmd"]
    joined = " ".join(cmd)
    assert "docker.sock" not in joined
    for i, tok in enumerate(cmd):
        if tok in ("-v", "--volume"):
            assert "docker.sock" not in cmd[i + 1]


def test_sandbox_cap_drop_all_behavioral():
    d = tempfile.mkdtemp()
    code = (
        "lines = open('/proc/self/status').read().splitlines()\n"
        "bnd = [l for l in lines if l.startswith('CapBnd:')][0].split()[1]\n"
        "print('CAPBND=' + bnd)\n"
        "try:\n"
        "    import os\n"
        "    os.chown('/tmp', 0, 0)\n"
        "    print('CHOWN_OK')\n"
        "except Exception:\n"
        "    print('CHOWN_FAIL')\n"
    )
    res = run_sandboxed(["python", "-c", code], project_dir=d, timeout=60)
    out = (res["stdout"] or "") + (res["stderr"] or "")
    assert "CAPBND=0000000000000000" in out
    assert "CHOWN_OK" not in out


def test_sandbox_no_new_privileges_behavioral():
    d = tempfile.mkdtemp()
    code = (
        "lines = open('/proc/self/status').read().splitlines()\n"
        "nn = [l for l in lines if l.startswith('NoNewPrivs:')][0].split()[1]\n"
        "print('NONEWPRIVS=' + nn)\n"
    )
    res = run_sandboxed(["python", "-c", code], project_dir=d, timeout=60)
    out = (res["stdout"] or "") + (res["stderr"] or "")
    assert "NONEWPRIVS=1" in out


def test_sandbox_cpus_throttled_behavioral():
    d = tempfile.mkdtemp()
    code = (
        "import os\n"
        "print('CPUMAX=' + open('/sys/fs/cgroup/cpu.max').read().strip())\n"
    )
    res = run_sandboxed(["python", "-c", code], project_dir=d, timeout=60)
    out = (res["stdout"] or "") + (res["stderr"] or "")
    assert "CPUMAX=50000 100000" in out
