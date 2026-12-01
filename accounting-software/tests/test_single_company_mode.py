import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))


@pytest.fixture
def single_app(tmp_path, monkeypatch):
    monkeypatch.setenv("ADMIN_PASSWORD", "OwnerPass123!")
    monkeypatch.setenv("SECRET_KEY", "single-mode-test")
    monkeypatch.setenv("SINGLE_COMPANY_MODE", "1")
    monkeypatch.setenv("OWNER_EMAIL", "eid.saeed11@outlook.com")
    from app import create_app

    app = create_app({
        "TESTING": True,
        "DATABASE_URL": f"sqlite:///{tmp_path / 'single.db'}",
    })
    return app


def test_only_configured_owner_can_login_and_register_is_disabled(single_app):
    client = single_app.test_client()
    assert client.get("/register").status_code == 404
    assert client.post("/login", json={"email": "other@example.com", "password": "OwnerPass123!"}).status_code == 401
    assert client.post("/login", json={"email": "eid.saeed11@outlook.com", "password": "OwnerPass123!"}).status_code == 200


def test_one_fixed_industrial_company(single_app):
    client = single_app.test_client()
    assert client.post("/login", json={"email": "eid.saeed11@outlook.com", "password": "OwnerPass123!"}).status_code == 200
    with client.session_transaction() as session:
        csrf = session["csrf_token"]
    payload = {
        "name": "A different submitted name",
        "company_type": "trading",
        "legal_form": "sole_proprietorship",
        "base_currency": "EGP",
        "fiscal_year_start_month": 1,
    }
    response = client.post("/companies/new", json=payload, headers={"X-CSRF-Token": csrf})
    assert response.status_code == 201
    assert response.json["company"]["name"] == "Eid Accounting System"
    assert response.json["company"]["company_type"] == "industrial"
    second = client.post("/companies/new", json=payload, headers={"X-CSRF-Token": csrf})
    assert second.status_code == 409
    assert client.get("/users").status_code == 404
