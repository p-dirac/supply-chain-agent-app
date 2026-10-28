from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session, joinedload

from app.core.db import get_db
from app.models import InventoryItem, Product, Vendor, VendorProduct
from app.schemas.schemas import (
    InventoryItemOut, InventoryAdjust, ProductOut, VendorOut, VendorCreate,
    VendorProductOut, VendorProductCreate, VendorCandidateOut,
)
from app.agents import db_tools

router = APIRouter(prefix="/api/inventory", tags=["inventory"])


@router.get("/items", response_model=list[InventoryItemOut])
def list_inventory(low_stock_only: bool = False, db: Session = Depends(get_db)):
    items = db.query(InventoryItem).options(joinedload(InventoryItem.product)).all()
    if low_stock_only:
        items = [i for i in items if (i.qty_on_hand - i.qty_reserved) <= i.reorder_point]
    return items


@router.post("/items/{item_id}/adjust", response_model=InventoryItemOut)
def adjust_inventory(item_id: str, body: InventoryAdjust, db: Session = Depends(get_db)):
    item = db.query(InventoryItem).get(item_id)
    if not item:
        raise HTTPException(404, "Inventory item not found")
    item.qty_on_hand = max(0, item.qty_on_hand + body.delta)
    db.commit()
    db.refresh(item)
    return item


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


# ---------- Vendor sourcing options (multi-vendor supplier comparison) ----------

@router.get("/vendor-products", response_model=list[VendorProductOut])
def list_vendor_products(product_id: str | None = None, db: Session = Depends(get_db)):
    q = db.query(VendorProduct).options(joinedload(VendorProduct.vendor))
    if product_id:
        q = q.filter(VendorProduct.product_id == product_id)
    return q.all()


@router.post("/vendor-products", response_model=VendorProductOut)
def create_vendor_product(body: VendorProductCreate, db: Session = Depends(get_db)):
    if not db.query(Vendor).get(body.vendor_id):
        raise HTTPException(404, "Vendor not found")
    if not db.query(Product).get(body.product_id):
        raise HTTPException(404, "Product not found")
    vp = VendorProduct(**body.model_dump())
    db.add(vp)
    db.commit()
    db.refresh(vp)
    return vp


@router.get("/products/{product_id}/vendor-options", response_model=list[VendorCandidateOut])
def scored_vendor_options(product_id: str, db: Session = Depends(get_db)):
    """The same cost/lead-time/reliability-scored vendor candidate list the
    supplier-scoring agent hands the LLM, sorted best-first. Lets the UI
    show the comparison a run would make without having to trigger one.
    """
    if not db.query(Product).get(product_id):
        raise HTTPException(404, "Product not found")
    return db_tools.vendor_candidates_for_product(db, product_id)
