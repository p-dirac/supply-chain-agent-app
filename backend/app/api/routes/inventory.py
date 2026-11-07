from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session, joinedload

from app.core.db import get_db
from app.models import InventoryItem, Product, Vendor, VendorProduct, Warehouse
from app.schemas.schemas import (
    InventoryItemOut,
    ProductOut,
    VendorOut,
    VendorCreate,
    VendorProductOut,
    VendorProductCreate,
    VendorCandidateOut,
    WarehouseOut,
)
from app.agents import db_tools

router = APIRouter(prefix="/api/inventory", tags=["inventory"])


@router.get("/warehouses", response_model=list[WarehouseOut])
def list_warehouses(db: Session = Depends(get_db)):
    return db.query(Warehouse).all()


@router.get("/items", response_model=list[InventoryItemOut])
def list_inventory(low_stock_only: bool = False, db: Session = Depends(get_db)):
    items = db.query(InventoryItem).options(joinedload(InventoryItem.product)).all()
    if low_stock_only:
        items = [i for i in items if (i.qty_on_hand - i.qty_reserved) <= i.reorder_point]
    return items


@router.get("/products", response_model=list[ProductOut])
def list_products(db: Session = Depends(get_db)):
    return db.query(Product).all()


@router.get("/vendors", response_model=list[VendorOut])
def list_vendors(db: Session = Depends(get_db)):
    return db.query(Vendor).all()


@router.post("/vendors", response_model=VendorOut)
def create_vendor(body: VendorCreate, db: Session = Depends(get_db)):
    vendor = Vendor(**body.model_dump())
    db.add(vendor)
    db.commit()
    db.refresh(vendor)
    return vendor


# --- Vendor sourcing options (multi-vendor supplier comparison) ---

@router.get("/vendor-products", response_model=list[VendorProductOut])
def list_vendor_products(product_id: int | None = None, db: Session = Depends(get_db)):
    query = db.query(VendorProduct)
    if product_id:
        query = query.filter(VendorProduct.product_id == product_id)
    return query.all()


@router.post("/vendor-products", response_model=VendorProductOut)
def create_vendor_product(body: VendorProductCreate, db: Session = Depends(get_db)):
    vendor_product = VendorProduct(**body.model_dump())
    db.add(vendor_product)
    db.commit()
    db.refresh(vendor_product)
    return vendor_product


@router.get("/products/{product_id}/vendor-options", response_model=list[VendorCandidateOut])
def scored_vendor_options(product_id: int, db: Session = Depends(get_db)):
    product = db.query(Product).get(product_id)
    if not product:
        raise HTTPException(404, "Product not found")
    return db_tools.vendor_candidates_for_product(db, product_id)
