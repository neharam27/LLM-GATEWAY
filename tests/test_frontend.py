"""The built web UI is served from the same origin as the API."""
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.core.frontend import mount_frontend


def make_app(tmp_path, build=True):
    if build:
        (tmp_path / "assets").mkdir()
        (tmp_path / "index.html").write_text("<html>the app</html>")
        (tmp_path / "assets" / "app-abc123.js").write_text("console.log(1)")
        (tmp_path / "favicon.txt").write_text("icon")
    (tmp_path.parent / "secret.txt").write_text("outside the build")
    app = FastAPI()

    @app.get("/v1/things")
    async def things():
        return ["real api"]

    mounted = mount_frontend(app, tmp_path)
    return app, mounted


def test_nothing_is_mounted_without_a_build(tmp_path):
    app, mounted = make_app(tmp_path, build=False)
    assert mounted is False
    assert TestClient(app).get("/").status_code == 404


def test_the_app_is_served_at_the_root_and_on_client_side_routes(tmp_path):
    client = TestClient(make_app(tmp_path)[0])
    for path in ("/", "/overview", "/requests/27f1174d", "/some/deep/route"):
        r = client.get(path)
        assert r.status_code == 200 and "the app" in r.text, path
        assert r.headers["cache-control"] == "no-cache"


def test_real_files_are_served_and_hashed_assets_are_cached_for_good(tmp_path):
    client = TestClient(make_app(tmp_path)[0])
    asset = client.get("/assets/app-abc123.js")
    assert asset.text == "console.log(1)" and "immutable" in asset.headers["cache-control"]
    assert client.get("/favicon.txt").text == "icon"


def test_the_api_still_answers_and_unknown_api_paths_are_json_404s(tmp_path):
    client = TestClient(make_app(tmp_path)[0])
    assert client.get("/v1/things").json() == ["real api"]
    for path in ("/v1/nope", "/v1/requests/x/y", "/health/deep", "/metrics/x", "/docs/x", "/openapi.json/x"):
        r = client.get(path)
        assert r.status_code == 404 and r.json() == {"detail": "Not Found"}, path


def test_paths_cannot_escape_the_build_folder(tmp_path):
    client = TestClient(make_app(tmp_path)[0])
    for path in ("/../secret.txt", "/%2e%2e/secret.txt", "/assets/../../secret.txt"):
        assert "outside the build" not in client.get(path).text, path


def test_missing_files_are_404s_not_the_app(tmp_path):
    client = TestClient(make_app(tmp_path)[0])
    for path in ("/favicon.ico", "/assets/missing.js", "/robots.txt"):
        assert client.get(path).status_code == 404, path
    # Ids with a dot in an earlier segment are still pages.
    assert "the app" in client.get("/requests/a.b/c").text
