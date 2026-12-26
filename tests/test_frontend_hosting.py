from backend.app.frontend import FRONTEND_DIST


def test_health_liveness_stays_lightweight(client):
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_readiness_checks_the_database(client):
    response = client.get("/health/ready")
    assert response.status_code == 200
    assert response.json() == {"status": "ready"}
    assert "postgresql" not in response.text
    assert "password" not in response.text.lower()


def test_spa_routes_return_the_react_app(client):
    if not (FRONTEND_DIST / "index.html").is_file():
        return
    for path in ("/", "/genie", "/orders", "/profile", "/login", "/cart"):
        response = client.get(path)
        assert response.status_code == 200, path
        assert "text/html" in response.headers["content-type"]
        assert "<div id=\"root\">" in response.text or "id=\"root\"" in response.text


def test_unknown_api_routes_do_not_return_the_react_app(client):
    response = client.get("/api/does-not-exist")
    assert response.status_code == 404
    assert "text/html" not in response.headers.get("content-type", "")
    assert "root" not in response.text

    health = client.get("/health/missing")
    assert health.status_code == 404
    assert "text/html" not in health.headers.get("content-type", "")
