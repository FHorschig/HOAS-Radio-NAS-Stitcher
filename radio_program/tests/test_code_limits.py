import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
MAX_FILE_LINES = 250
MAX_JS_LINE_LEN = 80


def test_python_app_file_line_limits() -> None:
    """Assert every app/**/*.py file is <= 250 lines."""
    app_dir = ROOT / "app"
    files = sorted(app_dir.rglob("*.py"))
    assert files
    violations = [
        f"{p.relative_to(ROOT)}: {len(p.read_text().splitlines())} lines"
        for p in files
        if len(p.read_text().splitlines()) > MAX_FILE_LINES
    ]
    assert not violations, "\n".join(violations)


def test_js_file_limits_and_safety() -> None:
    """Assert app/static/*.js are <= 250 lines, <= 80 chars, no innerHTML."""
    js_files = sorted((ROOT / "app" / "static").glob("*.js"))
    assert js_files
    violations: list[str] = []
    for path in js_files:
        lines = path.read_text(encoding="utf-8").splitlines()
        if len(lines) > MAX_FILE_LINES:
            violations.append(f"{path.name}: {len(lines)} > {MAX_FILE_LINES}")
        _check_js_lines(path.name, lines, violations)
    assert not violations, "\n".join(violations)


def _check_js_lines(
    name: str,
    lines: list[str],
    violations: list[str],
) -> None:
    """Record line-length and unsafe innerHTML violations for one JS file."""
    for idx, line in enumerate(lines, start=1):
        if len(line) > MAX_JS_LINE_LEN:
            violations.append(f"{name}:{idx}: len {len(line)}")
        if "innerHTML" in line:
            violations.append(f"{name}:{idx}: innerHTML forbidden")


def test_frontend_uses_strictly_relative_urls() -> None:
    """Assert index.html, manifest, and api.js use relative ./ paths."""
    static = ROOT / "app" / "static"
    html = (static / "index.html").read_text(encoding="utf-8")
    api_js = (static / "api.js").read_text(encoding="utf-8")
    manifest = json.loads(
        (static / "manifest.webmanifest").read_text(encoding="utf-8")
    )
    assert 'href="./styles.css"' in html and 'src="./app.js"' in html
    assert 'href="./manifest.webmanifest"' in html
    assert 'crossorigin="use-credentials"' in html and 'lang="de"' in html
    assert '"/api/' not in api_js and '"./api/' in api_js
    assert manifest["start_url"] == "./" and manifest["scope"] == "./"
    assert all(
        str(ic["src"]).startswith("./") and (static / ic["src"]).is_file()
        for ic in manifest["icons"]
    )
