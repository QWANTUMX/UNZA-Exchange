import base64
import hashlib
import hmac
import json
import os
import secrets
import time
from pathlib import Path

from fastapi import Depends, FastAPI, Header, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from google.auth.transport import requests as google_requests
from google.oauth2 import id_token as google_id_token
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
            if "owner_user_id" not in existing_cols:
                conn.execute(
                    text(
                        "ALTER TABLE business_profiles ADD COLUMN owner_user_id INTEGER"
                    )
                )


ensure_schema_columns()

BASE_DIR = Path(__file__).resolve().parent
GOOGLE_CLIENT_ID = os.getenv(
    "GOOGLE_CLIENT_ID",
    "189864318934-2l8qdo6h34popiced4ug8mu3cg29864b.apps.googleusercontent.com",
)
# Set SECRET_KEY in production environment variables for persistent sessions across restarts
SECRET_KEY = os.getenv("SECRET_KEY", "sb-hub-change-this-secret-key-in-production")
TOKEN_TTL_SECONDS = 60 * 60 * 24 * 7  # 7 days

app = FastAPI(title="Student Business (SB Hub) Backend", version="3.1.0")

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


# ==================== AUTHENTICATION HELPERS ====================
def hash_password(password: str) -> str:
    salt = secrets.token_hex(16)
    digest = hashlib.pbkdf2_hmac(
        "sha256", password.encode("utf-8"), salt.encode("utf-8"), 120_000
    ).hex()
    return f"pbkdf2_sha256${salt}${digest}"


def verify_password(password: str, stored_hash: str | None) -> bool:
    if not stored_hash:
        return False
    parts = stored_hash.split("$")
    if len(parts) != 3 or parts[0] != "pbkdf2_sha256":
        return False
    _, salt, expected_hex = parts
    actual_hex = hashlib.pbkdf2_hmac(
        "sha256", password.encode("utf-8"), salt.encode("utf-8"), 120_000
    ).hex()
    return hmac.compare_digest(actual_hex, expected_hex)


def _b64url_encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _b64url_decode(data: str) -> bytes:
    padding = "=" * (-len(data) % 4)
    return base64.urlsafe_b64decode(data + padding)


def create_access_token(user: models.User) -> str:
    header = _b64url_encode(json.dumps({"alg": "HS256", "typ": "JWT"}).encode("utf-8"))
    payload_data = {
        "sub": user.id,
        "email": user.email,
        "account_type": user.account_type,
        "exp": int(time.time()) + TOKEN_TTL_SECONDS,
    }
    payload = _b64url_encode(json.dumps(payload_data).encode("utf-8"))
    signing_input = f"{header}.{payload}".encode("ascii")
    sig = hmac.new(SECRET_KEY.encode("utf-8"), signing_input, hashlib.sha256).digest()
    return f"{header}.{payload}.{_b64url_encode(sig)}"


def decode_access_token(token: str) -> dict:
    try:
        parts = token.split(".")
        if len(parts) != 3:
            raise ValueError("Malformed token")
        header_b64, payload_b64, sig_b64 = parts
        signing_input = f"{header_b64}.{payload_b64}".encode("ascii")
        expected_sig = hmac.new(
            SECRET_KEY.encode("utf-8"), signing_input, hashlib.sha256
        ).digest()
        if not hmac.compare_digest(_b64url_decode(sig_b64), expected_sig):
            raise ValueError("Invalid signature")
        payload = json.loads(_b64url_decode(payload_b64).decode("utf-8"))
        if payload.get("exp", 0) < int(time.time()):
            raise ValueError("Token expired")
        return payload
    except Exception:
        raise HTTPException(status_code=401, detail="Invalid or expired session. Please sign in again.")


def serialize_user(user: models.User, db: Session) -> dict:
    biz = (
        db.query(models.BusinessProfile)
        .filter_by(owner_user_id=user.id)
        .first()
    )
    return {
        "id": user.id,
        "full_name": user.full_name,
        "email": user.email,
        "account_type": user.account_type,
        "university": user.university or "UNZA",
        "avatar_url": user.avatar_url,
        "business_id": biz.id if biz else None,
        "business_name": biz.business_name if biz else None,
    }


def get_current_user(
    authorization: str | None = Header(default=None),
    db: Session = Depends(get_db),
) -> models.User:
    if not authorization or not authorization.lower().startswith("bearer "):
        raise HTTPException(status_code=401, detail="Please sign in to access Student Business Hub.")
    token = authorization.split(" ", 1)[1].strip()
    payload = decode_access_token(token)
    user = db.query(models.User).filter_by(id=payload.get("sub")).first()
    if not user:
        raise HTTPException(status_code=401, detail="Account not found. Please sign in again.")
    return user


def require_business_user(
    current_user: models.User = Depends(get_current_user),
) -> models.User:
    if current_user.account_type != "business":
        raise HTTPException(
            status_code=403,
            detail="A Business account is required to manage stores and post listings.",
        )
    return current_user


# ==================== SCHEMAS ====================
class AuthRegister(BaseModel):
    full_name: str = Field(min_length=2, max_length=120)
    email: str = Field(min_length=5, max_length=255)
    password: str = Field(min_length=6, max_length=128)
    account_type: str = "normal"  # "normal" or "business"
    university: str | None = "UNZA"


class AuthLogin(BaseModel):
    email: str
    password: str


class GoogleAuthRequest(BaseModel):
    credential: str
    account_type: str | None = None  # Required only when creating a brand-new Google profile
    university: str | None = "UNZA"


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


# ==================== FRONTEND ROUTE ====================
@app.get("/", include_in_schema=False)
def serve_frontend():
    html_path = BASE_DIR / "index.html"
    if html_path.exists():
        return FileResponse(html_path)
    raise HTTPException(status_code=404, detail="index.html not found in project root.")


# ==================== AUTH ENDPOINTS ====================
@app.post("/api/auth/register", status_code=201)
def register_user(payload: AuthRegister, db: Session = Depends(get_db)):
    email = payload.email.strip().lower()
    if "@" not in email or "." not in email.split("@")[-1]:
        raise HTTPException(status_code=400, detail="Please enter a valid email address.")

    account_type = payload.account_type.strip().lower()
    if account_type not in ("normal", "business"):
        raise HTTPException(status_code=400, detail="Account type must be 'normal' or 'business'.")

    existing = db.query(models.User).filter_by(email=email).first()
    if existing:
        raise HTTPException(status_code=400, detail="An account with this email already exists. Please sign in.")

    user = models.User(
        full_name=payload.full_name.strip(),
        email=email,
        password_hash=hash_password(payload.password),
        account_type=account_type,
        university=(payload.university or "UNZA").strip(),
    )
    db.add(user)
    db.commit()
    db.refresh(user)

    token = create_access_token(user)
    return {
        "message": "Account created successfully",
        "access_token": token,
        "user": serialize_user(user, db),
    }


@app.post("/api/auth/login")
def login_user(payload: AuthLogin, db: Session = Depends(get_db)):
    email = payload.email.strip().lower()
    user = db.query(models.User).filter_by(email=email).first()
    if not user:
        raise HTTPException(status_code=401, detail="No account found with that email.")
    if not user.password_hash:
        raise HTTPException(
            status_code=400,
            detail="This account uses Google Sign-In. Please click 'Sign in with Google'.",
        )
    if not verify_password(payload.password, user.password_hash):
        raise HTTPException(status_code=401, detail="Incorrect email or password.")

    token = create_access_token(user)
    return {
        "message": "Signed in successfully",
        "access_token": token,
        "user": serialize_user(user, db),
    }


@app.post("/api/auth/google")
def google_sign_in(payload: GoogleAuthRequest, db: Session = Depends(get_db)):
    try:
        idinfo = google_id_token.verify_oauth2_token(
            payload.credential,
            google_requests.Request(),
            GOOGLE_CLIENT_ID,
        )
    except Exception:
        raise HTTPException(status_code=401, detail="Google token verification failed.")

    email = (idinfo.get("email") or "").strip().lower()
    google_sub = idinfo.get("sub")
    if not email or not google_sub or not idinfo.get("email_verified", False):
        raise HTTPException(status_code=401, detail="Google account email could not be verified.")

    full_name = (idinfo.get("name") or email.split("@")[0]).strip()
    avatar_url = idinfo.get("picture")

    user = db.query(models.User).filter_by(google_sub=google_sub).first()
    if not user:
        user = db.query(models.User).filter_by(email=email).first()
        if user:
            user.google_sub = google_sub
            if avatar_url and not user.avatar_url:
                user.avatar_url = avatar_url
            db.commit()
            db.refresh(user)

    # New Google user: require account type selection ("normal" or "business")
    if not user:
        account_type = (payload.account_type or "").strip().lower()
        if account_type not in ("normal", "business"):
            return {
                "needs_account_type": True,
                "email": email,
                "full_name": full_name,
                "avatar_url": avatar_url,
            }
        user = models.User(
            full_name=full_name,
            email=email,
            password_hash=None,
            account_type=account_type,
            university=(payload.university or "UNZA").strip(),
            google_sub=google_sub,
            avatar_url=avatar_url,
        )
        db.add(user)
        db.commit()
        db.refresh(user)

    token = create_access_token(user)
    return {
        "message": "Signed in with Google",
        "access_token": token,
        "user": serialize_user(user, db),
    }


@app.get("/api/auth/me")
def get_me(
    current_user: models.User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    return serialize_user(current_user, db)


# ==================== BUSINESS / MARKETPLACE ENDPOINTS ====================
@app.post("/api/businesses", status_code=201)
def register_business(
    payload: BusinessCreate,
    db: Session = Depends(get_db),
    current_user: models.User = Depends(require_business_user),
):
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
    data["owner_user_id"] = current_user.id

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
    business_id: int,
    payload: WhatsAppUpdate,
    db: Session = Depends(get_db),
    current_user: models.User = Depends(require_business_user),
):
    biz = db.query(models.BusinessProfile).filter_by(id=business_id).first()
    if not biz:
        raise HTTPException(status_code=404, detail="Business not found.")
    if biz.owner_user_id is not None and biz.owner_user_id != current_user.id:
        raise HTTPException(status_code=403, detail="You can only edit your own business.")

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
    business_id: int,
    payload: ThumbnailUpdate,
    db: Session = Depends(get_db),
    current_user: models.User = Depends(require_business_user),
):
    biz = db.query(models.BusinessProfile).filter_by(id=business_id).first()
    if not biz:
        raise HTTPException(status_code=404, detail="Business not found.")
    if biz.owner_user_id is not None and biz.owner_user_id != current_user.id:
        raise HTTPException(status_code=403, detail="You can only edit your own business.")

    biz.thumbnail_url = payload.thumbnail_url.strip()
    db.commit()
    db.refresh(biz)
    return {
        "message": "Store thumbnail updated",
        "business_id": biz.id,
        "thumbnail_url": biz.thumbnail_url,
    }


@app.get("/api/businesses")
def list_businesses(
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_current_user),
):
    businesses = db.query(models.BusinessProfile).all()
    return [
        {
            "id": b.id,
            "owner_user_id": b.owner_user_id,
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
def get_business_profile(
    business_id: int,
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_current_user),
):
    biz = db.query(models.BusinessProfile).filter_by(id=business_id).first()
    if not biz:
        raise HTTPException(status_code=404, detail="Business not found.")

    return {
        "id": biz.id,
        "owner_user_id": biz.owner_user_id,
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
    business_id: int,
    payload: ProductCreate,
    db: Session = Depends(get_db),
    current_user: models.User = Depends(require_business_user),
):
    biz = db.query(models.BusinessProfile).filter_by(id=business_id).first()
    if not biz:
        raise HTTPException(status_code=404, detail="Business not found.")
    if biz.owner_user_id is not None and biz.owner_user_id != current_user.id:
        raise HTTPException(status_code=403, detail="You can only add products to your own business.")

    product = models.Product(**payload.model_dump(), business_id=business_id)
    db.add(product)
    db.commit()
    db.refresh(product)
    return {"message": "Product listed successfully", "product_id": product.id}


@app.get("/api/products")
def list_products(
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_current_user),
):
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
def delete_product(
    product_id: int,
    db: Session = Depends(get_db),
    current_user: models.User = Depends(require_business_user),
):
    product = db.query(models.Product).filter_by(id=product_id).first()
    if not product:
        raise HTTPException(status_code=404, detail="Product not found.")
    if (
        product.business
        and product.business.owner_user_id is not None
        and product.business.owner_user_id != current_user.id
    ):
        raise HTTPException(status_code=403, detail="You can only remove your own listings.")
    db.delete(product)
    db.commit()
    return {"message": "Product removed"}


@app.post("/api/businesses/{business_id}/services", status_code=201)
def create_service(
    business_id: int,
    payload: ServiceCreate,
    db: Session = Depends(get_db),
    current_user: models.User = Depends(require_business_user),
):
    biz = db.query(models.BusinessProfile).filter_by(id=business_id).first()
    if not biz:
        raise HTTPException(status_code=404, detail="Business not found.")
    if biz.owner_user_id is not None and biz.owner_user_id != current_user.id:
        raise HTTPException(status_code=403, detail="You can only add services to your own business.")

    service = models.Service(**payload.model_dump(), business_id=business_id)
    db.add(service)
    db.commit()
    db.refresh(service)
    return {"message": "Service listed successfully", "service_id": service.id}


@app.get("/api/services")
def list_services(
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_current_user),
):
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
def delete_service(
    service_id: int,
    db: Session = Depends(get_db),
    current_user: models.User = Depends(require_business_user),
):
    service = db.query(models.Service).filter_by(id=service_id).first()
    if not service:
        raise HTTPException(status_code=404, detail="Service not found.")
    if (
        service.business
        and service.business.owner_user_id is not None
        and service.business.owner_user_id != current_user.id
    ):
        raise HTTPException(status_code=403, detail="You can only remove your own listings.")
    db.delete(service)
    db.commit()
    return {"message": "Service removed"}


@app.post("/api/businesses/{business_id}/portfolio", status_code=201)
def create_portfolio_item(
    business_id: int,
    payload: PortfolioCreate,
    db: Session = Depends(get_db),
    current_user: models.User = Depends(require_business_user),
):
    biz = db.query(models.BusinessProfile).filter_by(id=business_id).first()
    if not biz:
        raise HTTPException(status_code=404, detail="Business not found.")
    if biz.owner_user_id is not None and biz.owner_user_id != current_user.id:
        raise HTTPException(status_code=403, detail="You can only add photos to your own business.")

    item = models.PortfolioItem(**payload.model_dump(), business_id=business_id)
    db.add(item)
    db.commit()
    db.refresh(item)
    return {"message": "Portfolio item added successfully", "portfolio_id": item.id}