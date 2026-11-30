import sys
import threading

import pytest

from creative_studio.errors import ExternalToolError, OperationCancelled
from creative_studio.media.process import run_tool

PY = sys.executable


def test_captures_stdout_stderr_and_exit_code():
    result = run_tool([PY, "-c", "import sys; print('out'); print('err', file=sys.stderr); sys.exit(3)"])
    assert result.returncode == 3 and not result.ok
    assert result.stdout.strip() == "out"
    assert result.stderr_tail() == "err"


def test_non_utf8_output_does_not_raise():
    result = run_tool([PY, "-c", "import sys; sys.stdout.buffer.write(b'\\xff\\xfeok')"])
    assert result.ok and "ok" in result.stdout


def test_arguments_with_spaces_and_quotes_are_passed_verbatim():
    arg = 'C:\\my folder\\clip "1".mp4'
    result = run_tool([PY, "-c", "import sys; print(sys.argv[1])", arg])
    assert result.stdout.strip() == arg


def test_missing_program_raises_external_tool_error(tmp_path):
    with pytest.raises(ExternalToolError):
        run_tool([tmp_path / "does-not-exist.exe"])


def test_timeout_kills_process():
    with pytest.raises(ExternalToolError, match="did not finish"):
        run_tool([PY, "-c", "import time; time.sleep(30)"], timeout=0.5)


def test_cancellation_kills_process():
    flag = threading.Event()
    threading.Timer(0.3, flag.set).start()
    with pytest.raises(OperationCancelled):
        run_tool([PY, "-c", "import time; time.sleep(30)"], timeout=20, is_cancelled=flag.is_set)
