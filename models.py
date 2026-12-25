import datetime
from sqlalchemy import Column, DateTime, Float, ForeignKey, Integer, String, Text
from sqlalchemy.orm import declarative_base, relationship

Base = declarative_base()


class User(Base):
    __tablename__ = "users"

    id = Column(Integer, primary_key=True, index=True)
    full_name = Column(String(120), nullable=False)
    email = Column(String(255), unique=True, index=True, nullable=False)
    password_hash = Column(String(255), nullable=True)  # Nullable for Google-only accounts
    account_type = Column(String(20), nullable=False, default="normal")  # "normal" or "business"
    university = Column(String(100), default="UNZA", nullable=True)
    google_sub = Column(String(255), unique=True, index=True, nullable=True)
    avatar_url = Column(Text, nullable=True)
    created_at = Column(DateTime, default=datetime.datetime.utcnow)

    businesses = relationship("BusinessProfile", back_populates="owner_user")


class BusinessProfile(Base):
    __tablename__ = "business_profiles"

    id = Column(Integer, primary_key=True, index=True)
    owner_user_id = Column(Integer, ForeignKey("users.id"), nullable=True, index=True)
    business_name = Column(String(150), unique=True, index=True, nullable=False)
    owner_name = Column(String(100), nullable=False)
    university = Column(String(100), default="UNZA", nullable=True)
    category = Column(String(50), nullable=False)
    description = Column(Text, nullable=True)
    phone_number = Column(String(25), nullable=False)
    whatsapp_number = Column(String(25), nullable=False)
    location = Column(String(100), default="Main Campus", nullable=True)
    thumbnail_url = Column(Text, nullable=True)
    created_at = Column(DateTime, default=datetime.datetime.utcnow)

    owner_user = relationship("User", back_populates="businesses")

    products = relationship(
        "Product", back_populates="business", cascade="all, delete-orphan"
    )
    services = relationship(
        "Service", back_populates="business", cascade="all, delete-orphan"
    )
    portfolio = relationship(
        "PortfolioItem", back_populates="business", cascade="all, delete-orphan"
    )


class Product(Base):
    __tablename__ = "products"

    id = Column(Integer, primary_key=True, index=True)
    business_id = Column(Integer, ForeignKey("business_profiles.id"), nullable=False)
    title = Column(String(150), nullable=False)
    price_zmw = Column(Float, nullable=False)
    condition = Column(String(50), nullable=False)
    category = Column(String(50), nullable=False)
    description = Column(Text, nullable=True)
    image_url = Column(Text, nullable=True)
    created_at = Column(DateTime, default=datetime.datetime.utcnow)

    business = relationship("BusinessProfile", back_populates="products")


class Service(Base):
    __tablename__ = "services"

    id = Column(Integer, primary_key=True, index=True)
    business_id = Column(Integer, ForeignKey("business_profiles.id"), nullable=False)
    title = Column(String(150), nullable=False)
    rate_zmw = Column(Float, nullable=False)
    category = Column(String(50), nullable=True)
    description = Column(Text, nullable=False)
    delivery_time = Column(String(50), nullable=False)
    image_url = Column(Text, nullable=True)
    created_at = Column(DateTime, default=datetime.datetime.utcnow)

    business = relationship("BusinessProfile", back_populates="services")


class PortfolioItem(Base):
    __tablename__ = "portfolio_items"

    id = Column(Integer, primary_key=True, index=True)
    business_id = Column(Integer, ForeignKey("business_profiles.id"), nullable=False)
    title = Column(String(150), nullable=False)
    description = Column(Text, nullable=False)
    image_url = Column(Text, nullable=True)
    created_at = Column(DateTime, default=datetime.datetime.utcnow)

    business = relationship("BusinessProfile", back_populates="portfolio")