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


def test_page_starts_ready_without_external_assets() -> None:
    """Check the initial screen before the module or WebSocket can run."""
    member = Path(__file__).resolve().parents[1]
    html = (member / "static/index.html").read_text(encoding="utf-8")
    initial, _, _ = html.partition("<script")
    assert "Ready — tap Talk" in initial
    assert "reconnecting" not in initial.lower()
    assert "src=" not in html and "href=" not in html
