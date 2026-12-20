from contextlib import asynccontextmanager
from datetime import datetime, timezone
from typing import Annotated
from pathlib import Path as FilePath
from fastapi import Depends, FastAPI, File, HTTPException, Path, Query, UploadFile
from starlette.concurrency import run_in_threadpool
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import or_, select, update
from sqlalchemy.orm import Session
from . import models, openfoodfacts
from .database import Base, engine, get_db
from .schemas import ProductInput, ProductResponse, QuestionInput, LabelTextInput, LabelConfirmation
from .assessment import assessment, calculate_portion
from .main_types import NUTRIENTS
from .scanning import decode_barcodes, InvalidImage, MAX_BYTES
from .label_ocr import read_label
from .questions import answer_question, AIUnavailable
from .label_parser import parse_label

@asynccontextmanager
async def lifespan(app: FastAPI):
    Base.metadata.create_all(engine)
    yield

app = FastAPI(title="Nutrition API", version="0.1.0", lifespan=lifespan)
FRONTEND = FilePath(__file__).resolve().parent.parent / "frontend"
app.mount("/static", StaticFiles(directory=FRONTEND), name="static")

@app.get("/", include_in_schema=False)
def frontend():
    return FileResponse(FRONTEND / "index.html")
Barcode = Annotated[str, Path(pattern=r"^\d{8,14}$")]
Db = Annotated[Session, Depends(get_db)]


@app.get("/health")
def health():
    return {"status": "ok"}

@app.get("/products/search")
async def search_products(db: Db, q: Annotated[str, Query(min_length=2, max_length=120)]):
    q = q.strip()
    if len(q) < 2:
        raise HTTPException(status_code=422, detail="Search text must contain at least two non-space characters.")
    rows = db.scalars(select(models.Product).where(or_(models.Product.name.icontains(q, autoescape=True), models.Product.brand.icontains(q, autoescape=True))).limit(10)).all()
    candidates = [{"barcode": row.barcode, "name": row.name, "brand": row.brand, "quantity": row.quantity, "source": row.source} for row in rows]
    try:
        remote = await openfoodfacts.search_products(q)
        remote_available = True
    except openfoodfacts.UpstreamError:
        remote = []
        remote_available = False
    seen = {item["barcode"] for item in candidates}
    for item in remote:
        if item["barcode"] not in seen:
            candidates.append(item)
            seen.add(item["barcode"])
    return {"query": q, "candidates": candidates[:20], "remote_search_available": remote_available,
            "notice": "These are possible matches. Confirm the exact product, variant and label before using the data."}

@app.get("/products/{barcode}", response_model=ProductResponse)
async def product(barcode: Barcode, db: Db):
    item = db.get(models.Product, barcode)
    if item:
        if item.source == "Open Food Facts":
            return ProductResponse.model_validate(item).model_copy(update={"basis": "unknown", "serving_size": None})
        return item
    try:
        found = await openfoodfacts.fetch_product(barcode)
    except openfoodfacts.UpstreamError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    if found is None:
        raise HTTPException(status_code=404, detail="Product not found. Photograph the label and add its details.")
    imported = found.model_dump()
    imported.update(basis="unknown", serving_size=None)
    item = models.Product(barcode=barcode, **imported, source="Open Food Facts", source_url=f"https://world.openfoodfacts.org/product/{barcode}")
    db.add(item)
    try:
        db.commit()
    except Exception:
        db.rollback()
        existing = db.get(models.Product, barcode)
        if existing:
            if existing.source == "Open Food Facts":
                return ProductResponse.model_validate(existing).model_copy(update={"basis": "unknown", "serving_size": None})
            return existing
        raise
    db.refresh(item)
    return item

@app.put("/products/{barcode}", response_model=ProductResponse)
def save_product(barcode: Barcode, data: ProductInput, db: Db):
    item = db.get(models.Product, barcode)
    if item is None:
        item = models.Product(barcode=barcode, source="user label", **data.model_dump())
        db.add(item)
    else:
        for key, value in data.model_dump().items():
            setattr(item, key, value)
        item.source = "user label"
        item.source_url = None
    db.commit()
    db.refresh(item)
    return item

@app.get("/products/{barcode}/portion")
async def portion(barcode: Barcode, db: Db, amount: Annotated[float, Query(gt=0, le=10000, allow_inf_nan=False)]):
    item = await product(barcode, db)
    if item.basis == "unknown":
        raise HTTPException(status_code=422, detail="Nutrition basis is unknown; verify the label first.")
    return {"barcode": barcode, "amount": amount, "unit": item.basis,
            "nutrients": calculate_portion(item, amount),
            "note": "Values are estimates based on the product label per 100 g or ml. Missing values are unknown."}


@app.get("/products/{barcode}/assessment")
async def assess_product(barcode: Barcode, db: Db, amount: Annotated[float | None, Query(gt=0, le=10000, allow_inf_nan=False)] = None):
    item = await product(barcode, db)
    if item.basis == "unknown":
        raise HTTPException(status_code=422, detail="Nutrition basis is unknown; verify the label first.")
    chosen = amount if amount is not None else item.serving_size
    if chosen is None:
        raise HTTPException(status_code=422, detail="Specify an amount; this product has no known serving size.")
    return assessment(item, chosen)

@app.post("/scan/barcode", response_model=ProductResponse)
async def scan_barcode(db: Db, image: Annotated[UploadFile, File()]):
    try:
        contents = await image.read(MAX_BYTES + 1)
        try:
            barcodes = decode_barcodes(contents)
        except InvalidImage as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        if not barcodes:
            raise HTTPException(status_code=422, detail="No supported barcode found. Try a clearer photo.")
        if len(barcodes) > 1:
            raise HTTPException(status_code=422, detail="Multiple barcodes found. Photograph one product at a time.")
        return await product(barcodes[0], db)
    finally:
        await image.close()

@app.post("/scan/label")
async def scan_label(image: Annotated[UploadFile, File()]):
    try:
        contents = await image.read(MAX_BYTES + 1)
        try:
            return await run_in_threadpool(read_label, contents)
        except InvalidImage as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
    finally:
        await image.close()

@app.post("/scan/front")
async def scan_front(db: Db, image: Annotated[UploadFile, File()]):
    try:
        content = await image.read(MAX_BYTES + 1)
        try:
            ocr = await run_in_threadpool(read_label, content)
        except InvalidImage as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        lines = [line["text"].strip() for line in ocr["lines"] if len(line["text"].strip()) >= 3]
        if not lines:
            return {"ocr": ocr, "search": None, "notice":"No readable search text found; try another image or enter the product name."}
        query = max(lines, key=lambda line: len(line))[:120]
        result = await search_products(db, query)
        return {"ocr": ocr, "search": result,
                "notice":"The search uses text extracted from the image. Confirm the product; you can also search again with corrected text."}
    finally:
        await image.close()

@app.post("/products/{barcode}/questions")
async def ask_product(barcode: Barcode, request: QuestionInput, db: Db):
    item = await product(barcode, db)
    if request.amount is not None and item.basis == "unknown":
        raise HTTPException(status_code=422, detail="Nutrition basis is unknown; verify the label first.")
    try:
        return await answer_question(item, request.question, request.amount)
    except AIUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc

@app.post("/scan/label/draft")
def label_draft(request: LabelTextInput):
    return parse_label(request.text)

@app.post("/products/{barcode}/refresh", response_model=ProductResponse)
async def refresh_product(barcode: Barcode, db: Db):
    item = db.get(models.Product, barcode)
    if item is None:
        raise HTTPException(status_code=404, detail="Product not found in local database.")
    if item.source != "Open Food Facts":
        raise HTTPException(status_code=409, detail="Label-entered data cannot be replaced by an automatic refresh.")
    try:
        found = await openfoodfacts.fetch_product(barcode)
    except openfoodfacts.UpstreamError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    if found is None:
        raise HTTPException(status_code=404, detail="Product is no longer available from Open Food Facts; the cached record was kept.")
    values = found.model_dump()
    values.update(basis="unknown", serving_size=None)
    values["updated_at"] = datetime.now(timezone.utc)
    result = db.execute(update(models.Product).where(models.Product.barcode == barcode, models.Product.source == "Open Food Facts").values(**values))
    if result.rowcount != 1:
        db.rollback()
        raise HTTPException(status_code=409, detail="Product changed during refresh; no data was replaced.")
    db.commit()
    db.refresh(item)
    return item

@app.get("/compare")
async def compare_products(db: Db,
    first: Annotated[str, Query(pattern=r"^\d{8,14}$")],
    second: Annotated[str, Query(pattern=r"^\d{8,14}$")],
    amount: Annotated[float, Query(gt=0, le=10000, allow_inf_nan=False)] = 100):
    first_product = await product(first, db)
    second_product = await product(second, db)
    if first_product.basis == "unknown" or second_product.basis == "unknown":
        raise HTTPException(status_code=422, detail="Both products need a verified nutrition basis before comparison.")
    if first_product.basis != second_product.basis:
        raise HTTPException(status_code=422, detail="Products must use the same g or ml basis for equal-amount comparison.")
    first_summary = assessment(first_product, amount)
    second_summary = assessment(second_product, amount)
    delta = {name: None if getattr(first_product, name) is None or getattr(second_product, name) is None
             else round((getattr(first_product, name) - getattr(second_product, name)) * amount / 100, 2)
             for name in NUTRIENTS}
    return {"amount":amount, "unit":first_product.basis, "first":first_summary, "second":second_summary,
            "difference_first_minus_second":delta,
            "notice":"Equal quantities are not necessarily equal serving sizes. Compare current labels and your overall dietary needs."}



@app.post("/products/{barcode}/confirm-label", response_model=ProductResponse)
def confirm_label(barcode: Barcode, data: LabelConfirmation, db: Db):
    item = db.get(models.Product, barcode)
    if item is None:
        raise HTTPException(status_code=404, detail="Product not found in local database.")
    if item.source != "Open Food Facts":
        raise HTTPException(status_code=409, detail="Only unconfirmed imported records can be confirmed here.")
    # The caller must confirm the same version it actually reviewed.
    def as_utc(value):
        return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value.astimezone(timezone.utc)
    if as_utc(item.updated_at) != as_utc(data.expected_updated_at):
        raise HTTPException(status_code=409, detail="Product changed since you reviewed it; review the current record again.")
    previous_update = item.updated_at
    result = db.execute(update(models.Product).where(models.Product.barcode == barcode,
        models.Product.source == "Open Food Facts", models.Product.updated_at == previous_update)
        .values(basis=data.basis, serving_size=data.serving_size,
                source="Open Food Facts (label checked)", updated_at=datetime.now(timezone.utc)))
    if result.rowcount != 1:
        db.rollback()
        raise HTTPException(status_code=409, detail="Product changed during confirmation; review it again.")
    db.commit()
    db.refresh(item)
    return item


