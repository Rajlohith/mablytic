"""The .env.example files must match what the code actually reads."""
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BACKEND = ROOT / "backend"
NOT_APP_CONFIG = {"PORT", "PYTHON_VERSION"}  # supplied by the host, not application settings


def example_names(path):
    return set(re.findall(r"^#?\s*([A-Z][A-Z0-9_]{3,})=", path.read_text(), flags=re.M))


def code_names():
    found = set()
    for f in BACKEND.glob("*.py"):
        if f.name.startswith(("test_", "benchmark_", "run_", "http_test")):
            continue
        text = f.read_text()
        found |= set(re.findall(r'(?:getenv|environ\.get|_env_int|_env_float|_env_flag)\(\s*"([A-Z][A-Z0-9_]+)"', text))
        found |= set(re.findall(r'environ\["([A-Z][A-Z0-9_]+)"\]', text))
    return found


def test_every_variable_the_backend_reads_is_documented():
    from news_providers import ORDER, prefix
    dynamic = {f"{prefix(n)}_{s}" for n in ORDER for s in ("REFRESH_HOURS", "ENABLED")}
    dynamic |= {f"{prefix(n)}_PLAN" for n in ORDER if n != "GDELT"} | {"GNEWS_API_KEY", "MEDIASTACK_API_KEY", "NEWSAPI_API_KEY", "WORLDNEWS_API_KEY", "NEWSDATA_API_KEY"}
    missing = (code_names() | dynamic) - example_names(BACKEND / ".env.example") - NOT_APP_CONFIG
    assert not missing, f"Undocumented variables: {sorted(missing)}"


def test_example_contains_no_unused_obsolete_or_forbidden_variables():
    names = example_names(BACKEND / ".env.example")
    assert not [n for n in names if "CLOUDINARY" in n] and "GDELT_API_KEY" not in names and "NEWS_API_REFRESH_HOURS" not in names
    from news_providers import ORDER, prefix
    known = code_names() | {f"{prefix(n)}_{s}" for n in ORDER for s in ("REFRESH_HOURS", "ENABLED", "PLAN")} | {f"{p}_API_KEY" for p in ("GNEWS", "MEDIASTACK", "NEWSAPI", "WORLDNEWS", "NEWSDATA")}
    assert not (names - known), f"Documented but unused: {sorted(names - known)}"


def test_example_has_no_fake_key_placeholders_and_expected_gdelt_defaults():
    text = (BACKEND / ".env.example").read_text()
    for line in text.splitlines():
        m = re.match(r"([A-Z_]*(API_KEY|SECRET))=(.*)$", line)
        if m:
            assert m.group(3).strip() == "", f"{m.group(1)} must be blank in the template"
    for expect in ("GDELT_ENABLED=true", "GDELT_REFRESH_HOURS=72", "GDELT_MAX_RECORDS=10", "GNEWS_REFRESH_HOURS=48"):
        assert re.search(rf"^{expect}$", text, flags=re.M), expect


def test_frontend_example_matches_vite_usage_and_holds_no_secrets():
    used = set()
    for f in (ROOT / "web" / "src").rglob("*.ts*"):
        used |= set(re.findall(r"import\.meta\.env\.(VITE_[A-Z0-9_]+)", f.read_text()))
    vite = (ROOT / "web" / "vite.config.ts").read_text()
    used |= set(re.findall(r"process\.env\.(VITE_[A-Z0-9_]+)", vite))
    text = (ROOT / "web" / ".env.example").read_text()
    assert used <= example_names(ROOT / "web" / ".env.example") and example_names(ROOT / "web" / ".env.example") <= used
    code_lines = "\n".join(l for l in text.splitlines() if not l.lstrip().startswith("#")).replace("VITE_API_BASE_URL", "")
    assert not re.search(r"GEMINI|DATABASE_URL|JWT|GDELT|NEWS|_API_KEY", code_lines)


def test_env_files_are_gitignored_and_render_yaml_lists_gdelt_and_no_cloudinary():
    ignore = (ROOT / ".gitignore").read_text()
    assert re.search(r"^\.env", ignore, flags=re.M) or ".env" in ignore
    render = (ROOT / "render.yaml").read_text()
    assert "CLOUDINARY" not in render and "GDELT_REFRESH_HOURS" in render and "MABLYTIC_ENV" in render


def test_blank_allowed_origins_means_defaults(monkeypatch):
    import importlib, routes_v4
    monkeypatch.setenv("MABLYTIC_ALLOWED_ORIGINS", "")
    monkeypatch.setenv("MABLYTIC_ENV", "production")
    assert routes_v4._load_allowed_origins()  # does not raise
