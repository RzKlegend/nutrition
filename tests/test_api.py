import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool
from app.database import Base, get_db
from app.main import app
from app.openfoodfacts import convert_product

@pytest.fixture
def client():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    sessions = sessionmaker(bind=engine, expire_on_commit=False)
    def override():
        with sessions() as db:
            yield db
    app.dependency_overrides[get_db] = override
    with TestClient(app) as test_client:
        yield test_client
    app.dependency_overrides.clear()
    engine.dispose()

def test_manual_product_and_portion(client):
    data = {"name": "Example", "basis": "g", "protein_g": 20, "energy_kcal": 400, "sodium_mg": 300}
    result = client.put("/products/8901234567890", json=data)
    assert result.status_code == 200, result.text
    assert result.json()["sugar_g"] is None
    portion = client.get("/products/8901234567890/portion", params={"amount": 25}).json()
    assert portion["nutrients"]["protein_g"] == 5
    assert portion["nutrients"]["energy_kcal"] == 100
    assert portion["nutrients"]["sodium_mg"] == 75
    assert portion["nutrients"]["sugar_g"] is None

def test_invalid_input_and_unknown_basis(client):
    assert client.put("/products/nope", json={"name":"A"}).status_code == 422
    assert client.put("/products/8901234567890", json={"name":"A", "protein_g":-1}).status_code == 422
    assert client.put("/products/8901234567890", json={"name":"A"}).status_code == 200
    assert client.get("/products/8901234567890/portion?amount=20").status_code == 422

def test_off_conversion_missing_and_units():
    p = convert_product({"status":1,"product":{"product_name":"Snack", "product_quantity_unit":"g", "nutriments":{"proteins_100g": 10, "sodium_100g":0.2}}})
    assert p.protein_g == 10
    assert p.sodium_mg == 200
    assert p.basis == "unknown"
    assert p.added_sugar_g is None
    assert convert_product({"status":0}) is None

def test_off_lookup_cached(client, monkeypatch):
    calls = []
    async def fake_fetch(barcode):
        from app.schemas import ProductInput
        calls.append(barcode)
        return ProductInput(name="Pack", basis="g", protein_g=5)
    monkeypatch.setattr("app.openfoodfacts.fetch_product", fake_fetch)
    assert client.get("/products/8901234567890").json()["source"] == "Open Food Facts"
    assert client.get("/products/8901234567890").status_code == 200
    assert len(calls) == 1

def test_missing_and_upstream_failure(client, monkeypatch):
    async def missing(barcode): return None
    monkeypatch.setattr("app.openfoodfacts.fetch_product", missing)
    assert client.get("/products/8901234567890").status_code == 404
    async def failure(barcode):
        from app.openfoodfacts import UpstreamError
        raise UpstreamError("unavailable")
    monkeypatch.setattr("app.openfoodfacts.fetch_product", failure)
    assert client.get("/products/8901234567890").status_code == 502

def test_assessment_reference_values_and_missing(client):
    data = {"name":"Snack", "basis":"g", "serving_size": 50, "energy_kcal":400,
            "protein_g":20, "added_sugar_g":10, "saturated_fat_g":4, "sodium_mg":400}
    assert client.put("/products/8901234567890", json=data).status_code == 200
    response = client.get("/products/8901234567890/assessment")
    assert response.status_code == 200
    body = response.json()
    assert body["portion"] == {"amount":50, "unit":"g"}
    assert body["protein_g_per_100_kcal"] == 5
    assert body["adult_reference_percent"] == {"energy_kcal":10, "added_sugar_g":10, "saturated_fat_g":9.1, "sodium_mg":10}
    assert "fibre_g" in body["missing_nutrients"]
    assert body["nutrients"]["fibre_g"] is None
    assert client.get("/products/8901234567890/assessment?amount=25").json()["nutrients"]["protein_g"] == 5

def test_assessment_requires_portion_and_known_basis(client):
    client.put("/products/8901234567890", json={"name":"Snack", "basis":"g"})
    assert client.get("/products/8901234567890/assessment").status_code == 422
    client.put("/products/8901234567890", json={"name":"Snack"})
    assert client.get("/products/8901234567890/assessment?amount=30").status_code == 422

def test_photo_barcode_lookup(client):
    import io
    import zxingcpp
    from PIL import Image
    barcode = zxingcpp.create_barcode("890123456789", zxingcpp.BarcodeFormat.EAN13)
    encoded = zxingcpp.write_barcode_to_image(barcode, 400)
    img = Image.frombytes("L", (encoded.shape[1], encoded.shape[0]), bytes(encoded))
    buffer = io.BytesIO()
    img.save(buffer, format="PNG")
    code = barcode.text
    client.put(f"/products/{code}", json={"name":"Photo test", "basis":"g", "protein_g":10})
    result = client.post("/scan/barcode", files={"image":("product.png", buffer.getvalue(), "image/png")})
    assert result.status_code == 200, result.text
    assert result.json()["barcode"] == code
    assert result.json()["name"] == "Photo test"

def test_photo_bad_image(client):
    result = client.post("/scan/barcode", files={"image":("bad.png", b"not an image", "image/png")})
    assert result.status_code == 422

def test_label_endpoint_returns_reviewable_text(client, monkeypatch):
    expected = {"text": "Ingredients: oats", "lines": [{"text": "Ingredients: oats", "confidence": 0.99}], "notice": "Review"}
    monkeypatch.setattr("app.main.read_label", lambda content: expected)
    response = client.post("/scan/label", files={"image": ("label.png", b"image", "image/png")})
    assert response.status_code == 200
    assert response.json() == expected

def test_label_endpoint_rejects_bad_image(client):
    response = client.post("/scan/label", files={"image": ("bad.png", b"invalid", "image/png")})
    assert response.status_code == 422

def test_search_local_and_remote_deduplicates(client, monkeypatch):
    client.put("/products/8901234567890", json={"name":"Maggi noodles", "basis":"g"})
    async def fake_search(query):
        return [{"barcode":"8901234567890", "name":"Duplicate", "brand":None, "quantity":None, "source":"Open Food Facts"},
                {"barcode":"8901234567891", "name":"Maggi other", "brand":None, "quantity":None, "source":"Open Food Facts"}]
    monkeypatch.setattr("app.openfoodfacts.search_products", fake_search)
    result = client.get("/products/search", params={"q":"Maggi"})
    assert result.status_code == 200, result.text
    assert [p["barcode"] for p in result.json()["candidates"]] == ["8901234567890", "8901234567891"]
    assert result.json()["remote_search_available"] is True

def test_search_offline_keeps_local_results(client, monkeypatch):
    client.put("/products/8901234567890", json={"name":"Maggi noodles"})
    async def fail(query):
        from app.openfoodfacts import UpstreamError
        raise UpstreamError("unavailable")
    monkeypatch.setattr("app.openfoodfacts.search_products", fail)
    result = client.get("/products/search?q=Maggi")
    assert result.status_code == 200
    assert len(result.json()["candidates"]) == 1
    assert result.json()["remote_search_available"] is False

def test_front_photo_search_needs_confirmation(client, monkeypatch):
    client.put("/products/8901234567890", json={"name":"Maggi noodles"})
    monkeypatch.setattr("app.main.read_label", lambda content: {"text":"Maggi noodles", "lines":[{"text":"Maggi noodles", "confidence":0.9}], "notice":"Review"})
    async def fake_search(query): return []
    monkeypatch.setattr("app.openfoodfacts.search_products", fake_search)
    result = client.post("/scan/front", files={"image":("photo.png", b"image", "image/png")})
    assert result.status_code == 200, result.text
    assert result.json()["search"]["candidates"][0]["barcode"] == "8901234567890"
    assert "Confirm" in result.json()["notice"]

def test_question_endpoint_unconfigured(client, monkeypatch):
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.delenv("OPENAI_MODEL", raising=False)
    client.put("/products/8901234567890", json={"name":"Snack", "basis":"g"})
    response = client.post("/products/8901234567890/questions", json={"question":"How much protein?"})
    assert response.status_code == 503
    assert "not configured" in response.json()["detail"]

def test_question_endpoint_sends_grounded_context(client, monkeypatch):
    import json
    monkeypatch.setenv("OPENAI_API_KEY", "test-key")
    monkeypatch.setenv("OPENAI_MODEL", "test-model")
    sent = {}
    class FakeResponse:
        output_text = "The portion contains 5 g of protein."
    class Responses:
        async def create(self, **kwargs):
            sent.update(kwargs)
            return FakeResponse()
    class FakeClient:
        def __init__(self, **kwargs): self.responses = Responses()
        async def __aenter__(self): return self
        async def __aexit__(self, *args): pass
    monkeypatch.setattr("app.questions.AsyncOpenAI", FakeClient)
    client.put("/products/8901234567890", json={"name":"Snack", "basis":"g", "protein_g":20})
    response = client.post("/products/8901234567890/questions", json={"question":"How much protein?", "amount":25})
    assert response.status_code == 200, response.text
    context = json.loads(sent["input"])
    assert context["product"]["portion"]["nutrients"]["protein_g"] == 5
    assert context["product"]["nutrients_per_100"]["added_sugar_g"] is None
    assert sent["store"] is False
    assert response.json()["product_context"]["source"] == "user label"
    assert client.post("/products/8901234567890/questions", json={"question":"  "}).status_code == 422

def test_question_with_unknown_basis_rejects_amount(client):
    client.put("/products/8901234567890", json={"name":"Snack"})
    result = client.post("/products/8901234567890/questions", json={"question":"What is this?", "amount":25})
    assert result.status_code == 422

def test_label_draft_extracts_unambiguous_fields(client):
    text = "Nutrition per 100 g\nEnergy 400 kcal\nProtein 12 g\nAdded sugars 3 g\nSodium 250 mg\nIngredients: oats, milk"
    result = client.post("/scan/label/draft", json={"text":text})
    assert result.status_code == 200
    data = result.json()
    assert data["draft"] == {"basis":"g", "energy_kcal":400, "protein_g":12, "added_sugar_g":3, "sodium_mg":250, "ingredients":"oats, milk"}
    assert data["evidence"]["protein_g"] == "Protein 12 g"
    assert data["nutrition_basis_ambiguous"] is False

def test_label_draft_omits_multiple_columns_and_conflicts(client):
    text = "Per 100 g\nProtein 12 g 4 g\nFat 8 g\nFat 9 g\nAdded sugars 4 g\nIngredients: oats"
    data = client.post("/scan/label/draft", json={"text":text}).json()
    assert "protein_g" not in data["draft"]
    assert "fat_g" not in data["draft"]
    assert data["conflicts"] == ["fat_g"]
    assert data["draft"]["added_sugar_g"] == 4
    mixed = client.post("/scan/label/draft", json={"text":"per 100 g per serving\nProtein 12 g\nIngredients: oats"}).json()
    assert mixed["nutrition_basis_ambiguous"] is True
    assert "protein_g" not in mixed["draft"]
    assert mixed["draft"]["ingredients"] == "oats"

def test_label_draft_requires_explicit_basis_and_units(client):
    text = "Protein 12 g\nSodium 250 mg\nIngredients: oats"
    data = client.post("/scan/label/draft", json={"text":text}).json()
    assert data["draft"] == {"ingredients":"oats"}
    assert data["nutrition_basis_ambiguous"] is True
    text = "per 100 g\nProtein < 1 g\nEnergy 400 kJ\nSodium 250"
    assert client.post("/scan/label/draft", json={"text":text}).json()["draft"] == {"basis":"g"}

def test_refresh_updates_only_imported_product(client, monkeypatch):
    from app.schemas import ProductInput
    responses = [ProductInput(name="Old", basis="g", protein_g=3), ProductInput(name="New", basis="g", protein_g=5)]
    async def fake_fetch(barcode): return responses.pop(0)
    monkeypatch.setattr("app.openfoodfacts.fetch_product", fake_fetch)
    assert client.get("/products/8901234567890").json()["name"] == "Old"
    refreshed = client.post("/products/8901234567890/refresh")
    assert refreshed.status_code == 200
    assert refreshed.json()["name"] == "New"
    assert client.get("/products/8901234567890").json()["protein_g"] == 5

def test_refresh_protects_manual_data_and_handles_missing(client, monkeypatch):
    client.put("/products/8901234567890", json={"name":"From label", "basis":"g"})
    async def should_not_fetch(barcode): raise AssertionError("manual data must be protected")
    monkeypatch.setattr("app.openfoodfacts.fetch_product", should_not_fetch)
    assert client.post("/products/8901234567890/refresh").status_code == 409
    assert client.get("/products/8901234567890").json()["name"] == "From label"
    assert client.post("/products/8901234567891/refresh").status_code == 404

def test_refresh_keeps_cache_on_upstream_failure(client, monkeypatch):
    from app.schemas import ProductInput
    from app.openfoodfacts import UpstreamError
    async def initial(barcode): return ProductInput(name="Cached", basis="g")
    monkeypatch.setattr("app.openfoodfacts.fetch_product", initial)
    assert client.get("/products/8901234567890").status_code == 200
    async def fail(barcode): raise UpstreamError("unavailable")
    monkeypatch.setattr("app.openfoodfacts.fetch_product", fail)
    assert client.post("/products/8901234567890/refresh").status_code == 502
    assert client.get("/products/8901234567890").json()["name"] == "Cached"

def test_compare_equal_amounts_and_missing_values(client):
    client.put("/products/8901234567890", json={"name":"A", "basis":"g", "protein_g":20, "energy_kcal":400})
    client.put("/products/8901234567891", json={"name":"B", "basis":"g", "protein_g":10, "energy_kcal":300, "sodium_mg":100})
    response = client.get("/compare", params={"first":"8901234567890", "second":"8901234567891", "amount":50})
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["first"]["nutrients"]["protein_g"] == 10
    assert body["second"]["nutrients"]["protein_g"] == 5
    assert body["difference_first_minus_second"]["protein_g"] == 5
    assert body["difference_first_minus_second"]["energy_kcal"] == 50
    assert body["difference_first_minus_second"]["sodium_mg"] is None

def test_compare_rejects_mismatched_or_unknown_bases(client):
    client.put("/products/8901234567890", json={"name":"A", "basis":"g"})
    client.put("/products/8901234567891", json={"name":"B", "basis":"ml"})
    params = {"first":"8901234567890", "second":"8901234567891"}
    assert client.get("/compare", params=params).status_code == 422
    client.put("/products/8901234567891", json={"name":"B"})
    assert client.get("/compare", params=params).status_code == 422
    params["second"] = "bad"
    assert client.get("/compare", params=params).status_code == 422

def test_imported_basis_requires_label_confirmation(client, monkeypatch):
    from app.schemas import ProductInput
    async def fake_fetch(barcode): return ProductInput(name="Imported", basis="g", protein_g=10)
    monkeypatch.setattr("app.openfoodfacts.fetch_product", fake_fetch)
    # Existing imported cache records may have a legacy inferred basis.
    first = client.get("/products/8901234567890")
    second = client.get("/products/8901234567890")
    assert first.status_code == 200
    assert first.json()["basis"] == "unknown"
    assert second.json()["basis"] == "unknown"
    assert client.get("/products/8901234567890/portion?amount=50").status_code == 422
    client.put("/products/8901234567890", json={"name":"Confirmed label", "basis":"g", "protein_g":10})
    assert client.get("/products/8901234567890/portion?amount=50").json()["nutrients"]["protein_g"] == 5

def test_off_modifier_does_not_become_exact_value():
    result = convert_product({"status":1, "product":{"product_name":"Snack", "product_quantity_unit":"g", "nutriments":{"proteins_100g":10,"proteins_modifier":"<","sugars_100g":3}}})
    assert result.basis == "unknown"
    assert result.protein_g is None
    assert result.sugar_g == 3



def test_confirm_imported_label_preserves_fields_and_source(client, monkeypatch):
    from app.schemas import ProductInput
    async def fake_fetch(barcode): return ProductInput(name="Imported", protein_g=10, ingredients="Oats")
    monkeypatch.setattr("app.openfoodfacts.fetch_product", fake_fetch)
    reviewed = client.get("/products/8901234567890").json()
    assert reviewed["basis"] == "unknown"
    payload = {"basis":"g", "serving_size":40, "exact_product_and_values_match_label":True, "expected_updated_at":reviewed["updated_at"]}
    result = client.post("/products/8901234567890/confirm-label", json=payload)
    assert result.status_code == 200, result.text
    assert result.json()["source"] == "Open Food Facts (label checked)"
    assert result.json()["source_url"].endswith("8901234567890")
    assert result.json()["ingredients"] == "Oats"
    assert client.get("/products/8901234567890/assessment").json()["nutrients"]["protein_g"] == 4
    assert client.post("/products/8901234567890/refresh").status_code == 409

def test_confirm_label_requires_explicit_confirmation(client, monkeypatch):
    from app.schemas import ProductInput
    async def fake_fetch(barcode): return ProductInput(name="Imported")
    monkeypatch.setattr("app.openfoodfacts.fetch_product", fake_fetch)
    client.get("/products/8901234567890")
    assert client.post("/products/8901234567890/confirm-label", json={"basis":"g"}).status_code == 422
    assert client.post("/products/8901234567890/confirm-label", json={"basis":"g", "exact_product_and_values_match_label":False}).status_code == 422
    assert client.get("/products/8901234567890").json()["basis"] == "unknown"

def test_confirm_label_rejects_stale_review(client, monkeypatch):
    from app.schemas import ProductInput
    products = [ProductInput(name="Old", protein_g=10), ProductInput(name="Updated", protein_g=20)]
    async def fake_fetch(barcode): return products.pop(0)
    monkeypatch.setattr("app.openfoodfacts.fetch_product", fake_fetch)
    old = client.get("/products/8901234567890").json()
    assert client.post("/products/8901234567890/refresh").status_code == 200
    result = client.post("/products/8901234567890/confirm-label", json={"basis":"g", "exact_product_and_values_match_label":True, "expected_updated_at":old["updated_at"]})
    assert result.status_code == 409
    current = client.get("/products/8901234567890").json()
    assert current["name"] == "Updated"
    assert current["basis"] == "unknown"

def test_frontend_and_assets_are_served(client):
    page = client.get("/")
    assert page.status_code == 200
    assert "Eat a little" in page.text
    assert client.get("/static/app.js").status_code == 200
    assert client.get("/static/style.css").status_code == 200
