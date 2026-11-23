import os
from pathlib import Path
from fastapi import Depends, FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
from sqlalchemy import inspect, text
from sqlalchemy.orm import Session

import models
from database import SessionLocal, engine

models.Base.metadata.create_all(bind=engine)


def ensure_schema_columns():
    """Safely add new columns to existing PostgreSQL/SQLite tables without dropping data."""
    inspector = inspect(engine)
    if "business_profiles" in inspector.get_table_names():
        existing_cols = {col["name"] for col in inspector.get_columns("business_profiles")}
        with engine.begin() as conn:
            if "university" not in existing_cols:
                conn.execute(
                    text(
                        "ALTER TABLE business_profiles ADD COLUMN university VARCHAR(100) DEFAULT 'UNZA'"
                    )
                )
            if "thumbnail_url" not in existing_cols:
                conn.execute(
                    text(
                        "ALTER TABLE business_profiles ADD COLUMN thumbnail_url TEXT"
                    )
                )


ensure_schema_columns()

BASE_DIR = Path(__file__).resolve().parent

app = FastAPI(title="Student Business (SB Hub) Backend", version="3.0.0")

# Configure CORS via ALLOWED_ORIGINS env var in production (comma-separated)
raw_origins = os.getenv("ALLOWED_ORIGINS", "*")
allowed_origins = (
    ["*"]
    if raw_origins.strip() == "*"
    else [o.strip() for o in raw_origins.split(",") if o.strip()]
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=allowed_origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


class BusinessCreate(BaseModel):
    business_name: str
    owner_name: str
    university: str | None = "UNZA"
    category: str
    description: str | None = None
    phone_number: str
    whatsapp_number: str | None = None
    location: str | None = "Main Campus"
    thumbnail_url: str | None = None


class WhatsAppUpdate(BaseModel):
    whatsapp_number: str


class ThumbnailUpdate(BaseModel):
    thumbnail_url: str


class ProductCreate(BaseModel):
    title: str
    price_zmw: float = Field(gt=0)
    condition: str
    category: str
    description: str | None = None
    image_url: str | None = None


class ServiceCreate(BaseModel):
    title: str
    rate_zmw: float = Field(gt=0)
    category: str | None = "Other"
    description: str
    delivery_time: str
    image_url: str | None = None


class PortfolioCreate(BaseModel):
    title: str
    description: str
    image_url: str | None = None


@app.get("/", include_in_schema=False)
def serve_frontend():
    html_path = BASE_DIR / "index.html"
    if html_path.exists():
        return FileResponse(html_path)
    raise HTTPException(status_code=404, detail="index.html not found in project root.")


@app.post("/api/businesses", status_code=201)
def register_business(payload: BusinessCreate, db: Session = Depends(get_db)):
    existing = (
        db.query(models.BusinessProfile)
        .filter_by(business_name=payload.business_name)
        .first()
    )
    if existing:
        raise HTTPException(
            status_code=400, detail="Business name is already registered."
        )

    data = payload.model_dump()
    if not data.get("whatsapp_number"):
        data["whatsapp_number"] = data["phone_number"]

    biz = models.BusinessProfile(**data)
    db.add(biz)
    db.commit()
    db.refresh(biz)
    return {
        "message": "Business registered successfully",
        "business_id": biz.id,
        "business_name": biz.business_name,
        "whatsapp_number": biz.whatsapp_number,
    }


@app.patch("/api/businesses/{business_id}/whatsapp")
def update_business_whatsapp(
    business_id: int, payload: WhatsAppUpdate, db: Session = Depends(get_db)
):
    biz = db.query(models.BusinessProfile).filter_by(id=business_id).first()
    if not biz:
        raise HTTPException(status_code=404, detail="Business not found.")

    biz.whatsapp_number = payload.whatsapp_number.strip()
    db.commit()
    db.refresh(biz)
    return {
        "message": "WhatsApp business number updated",
        "business_id": biz.id,
        "whatsapp_number": biz.whatsapp_number,
    }


@app.patch("/api/businesses/{business_id}/thumbnail")
def update_business_thumbnail(
    business_id: int, payload: ThumbnailUpdate, db: Session = Depends(get_db)
):
    biz = db.query(models.BusinessProfile).filter_by(id=business_id).first()
    if not biz:
        raise HTTPException(status_code=404, detail="Business not found.")

    biz.thumbnail_url = payload.thumbnail_url.strip()
    db.commit()
    db.refresh(biz)
    return {
        "message": "Store thumbnail updated",
        "business_id": biz.id,
        "thumbnail_url": biz.thumbnail_url,
    }


@app.get("/api/businesses")
def list_businesses(db: Session = Depends(get_db)):
    businesses = db.query(models.BusinessProfile).all()
    return [
        {
            "id": b.id,
            "business_name": b.business_name,
            "owner_name": b.owner_name,
            "university": b.university or "UNZA",
            "category": b.category,
            "description": b.description,
            "phone_number": b.phone_number,
            "whatsapp_number": b.whatsapp_number,
            "location": b.location,
            "thumbnail_url": b.thumbnail_url,
            "products_count": len(b.products),
            "services_count": len(b.services),
            "portfolio_count": len(b.portfolio),
        }
        for b in businesses
    ]


@app.get("/api/businesses/{business_id}")
def get_business_profile(business_id: int, db: Session = Depends(get_db)):
    biz = db.query(models.BusinessProfile).filter_by(id=business_id).first()
    if not biz:
        raise HTTPException(status_code=404, detail="Business not found.")

    return {
        "id": biz.id,
        "business_name": biz.business_name,
        "owner_name": biz.owner_name,
        "university": biz.university or "UNZA",
        "category": biz.category,
        "description": biz.description,
        "phone_number": biz.phone_number,
        "whatsapp_number": biz.whatsapp_number,
        "location": biz.location,
        "thumbnail_url": biz.thumbnail_url,
        "products": [
            {
                "id": p.id,
                "title": p.title,
                "price_zmw": p.price_zmw,
                "condition": p.condition,
                "category": p.category,
                "description": p.description,
                "image_url": p.image_url,
            }
            for p in biz.products
        ],
        "services": [
            {
                "id": s.id,
                "title": s.title,
                "rate_zmw": s.rate_zmw,
                "category": s.category,
                "description": s.description,
                "delivery_time": s.delivery_time,
                "image_url": s.image_url,
            }
            for s in biz.services
        ],
        "portfolio": [
            {
                "id": item.id,
                "title": item.title,
                "description": item.description,
                "image_url": item.image_url,
            }
            for item in biz.portfolio
        ],
    }


@app.post("/api/businesses/{business_id}/products", status_code=201)
def create_product(
    business_id: int, payload: ProductCreate, db: Session = Depends(get_db)
):
    biz = db.query(models.BusinessProfile).filter_by(id=business_id).first()
    if not biz:
        raise HTTPException(status_code=404, detail="Business not found.")

    product = models.Product(**payload.model_dump(), business_id=business_id)
    db.add(product)
    db.commit()
    db.refresh(product)
    return {"message": "Product listed successfully", "product_id": product.id}


@app.get("/api/products")
def list_products(db: Session = Depends(get_db)):
    products = db.query(models.Product).all()
    return [
        {
            "id": p.id,
            "business_id": p.business_id,
            "business_name": p.business.business_name if p.business else None,
            "business_thumbnail": p.business.thumbnail_url if p.business else None,
            "university": (p.business.university or "UNZA") if p.business else "UNZA",
            "whatsapp_number": p.business.whatsapp_number if p.business else None,
            "title": p.title,
            "price_zmw": p.price_zmw,
            "condition": p.condition,
            "category": p.category,
            "description": p.description,
            "image_url": p.image_url,
        }
        for p in products
    ]


@app.delete("/api/products/{product_id}")
def delete_product(product_id: int, db: Session = Depends(get_db)):
    product = db.query(models.Product).filter_by(id=product_id).first()
    if not product:
        raise HTTPException(status_code=404, detail="Product not found.")
    db.delete(product)
    db.commit()
    return {"message": "Product removed"}


@app.post("/api/businesses/{business_id}/services", status_code=201)
def create_service(
    business_id: int, payload: ServiceCreate, db: Session = Depends(get_db)
):
    biz = db.query(models.BusinessProfile).filter_by(id=business_id).first()
    if not biz:
        raise HTTPException(status_code=404, detail="Business not found.")

    service = models.Service(**payload.model_dump(), business_id=business_id)
    db.add(service)
    db.commit()
    db.refresh(service)
    return {"message": "Service listed successfully", "service_id": service.id}


@app.get("/api/services")
def list_services(db: Session = Depends(get_db)):
    services = db.query(models.Service).all()
    return [
        {
            "id": s.id,
            "business_id": s.business_id,
            "business_name": s.business.business_name if s.business else None,
            "business_thumbnail": s.business.thumbnail_url if s.business else None,
            "university": (s.business.university or "UNZA") if s.business else "UNZA",
            "whatsapp_number": s.business.whatsapp_number if s.business else None,
            "title": s.title,
            "rate_zmw": s.rate_zmw,
            "category": s.category,
            "description": s.description,
            "delivery_time": s.delivery_time,
            "image_url": s.image_url,
        }
        for s in services
    ]


@app.delete("/api/services/{service_id}")
def delete_service(service_id: int, db: Session = Depends(get_db)):
    service = db.query(models.Service).filter_by(id=service_id).first()
    if not service:
        raise HTTPException(status_code=404, detail="Service not found.")
    db.delete(service)
    db.commit()
    return {"message": "Service removed"}


@app.post("/api/businesses/{business_id}/portfolio", status_code=201)
def create_portfolio_item(
    business_id: int, payload: PortfolioCreate, db: Session = Depends(get_db)
):
    biz = db.query(models.BusinessProfile).filter_by(id=business_id).first()
    if not biz:
        raise HTTPException(status_code=404, detail="Business not found.")

    item = models.PortfolioItem(**payload.model_dump(), business_id=business_id)
    db.add(item)
    db.commit()
    db.refresh(item)
    return {"message": "Portfolio item added successfully", "portfolio_id": item.id}