import subprocess
from pathlib import Path


def test_voice_page() -> None:
    member = Path(__file__).resolve().parents[1]
    completed = subprocess.run(
        ["node", "--test", "tests/voice_page.test.mjs"],
        cwd=member,
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert completed.returncode == 0, completed.stdout + completed.stderr
