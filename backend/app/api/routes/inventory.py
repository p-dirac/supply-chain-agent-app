from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session, joinedload

from app.core.db import get_db
from app.models import InventoryItem, Product, Vendor, Warehouse
from app.schemas.schemas import InventoryItemOut, InventoryAdjust, ProductOut, VendorOut, VendorCreate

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
