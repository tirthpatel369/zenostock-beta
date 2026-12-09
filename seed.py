"""Idempotent database seeding script for ApexStock IMS.

Seeds:
- 3 test users across Admin, Manager, and Staff roles
- 2 suppliers
- 5 dummy products (including low-stock items for immediate alert visibility)
- Sample stock movements, Purchase Order, Sales Order, and default System Settings
"""

from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.logging_config import configure_logging, get_logger
from app.core.security import hash_password
from app.db.base import Base, utc_now
from app.db.session import get_engine, get_session_factory
from app.models.enterprise import Organization, Warehouse, WarehouseStock
from app.models.order import (
    PurchaseOrder,
    PurchaseOrderItem,
    PurchaseOrderStatus,
    SalesOrder,
    SalesOrderItem,
    SalesOrderStatus,
)
from app.models.product import MovementType, Product, StockMovement
from app.models.settings import SystemSetting
from app.models.supplier import Supplier
from app.models.user import User, UserRole

logger = get_logger(__name__)


def seed_database(db: Session) -> dict[str, int]:
    """Populate initial demo organization, users, warehouses, suppliers, products, and sample orders if absent."""
    created_counts = {"users": 0, "suppliers": 0, "products": 0, "orders": 0, "warehouses": 0}

    default_org = db.scalar(select(Organization).where(Organization.slug == "zenostock-enterprise"))
    if default_org is None:
        default_org = Organization(
            name="ZenoStock Logistics Pvt. Ltd.",
            slug="zenostock-enterprise",
            plan_tier="Enterprise",
            subscription_status="Active",
            max_users=50,
            max_skus=5000,
            gstin="24AABCU9603R1ZM",
            state_code="24",
            contact_email="ops@zenostock.example.com",
        )
        db.add(default_org)
        db.flush()

    demo_users = [
        ("admin", "admin@apexstock.example.com", "Elena Vance (Admin)", "AdminPass123!", UserRole.ADMIN),
        ("manager", "manager@apexstock.example.com", "Marcus Chen (Manager)", "ManagerPass123!", UserRole.MANAGER),
        ("staff", "staff@apexstock.example.com", "Jordan Taylor (Staff)", "StaffPass123!", UserRole.STAFF),
        ("auditor", "auditor@zenostock.example.com", "Priya Mehta (Auditor)", "AuditorPass123!", UserRole.AUDITOR),
    ]
    users_by_name: dict[str, User] = {}
    for username, email, full_name, raw_pw, role in demo_users:
        existing = db.scalar(select(User).where(User.username == username))
        if existing is None:
            user = User(
                username=username,
                email=email,
                full_name=full_name,
                password_hash=hash_password(raw_pw),
                role=role,
                organization_id=default_org.id,
                is_active=True,
            )
            db.add(user)
            db.flush()
            users_by_name[username] = user
            created_counts["users"] += 1
        else:
            if existing.organization_id is None:
                existing.organization_id = default_org.id
            users_by_name[username] = existing

    demo_suppliers = [
        {
            "vendor_name": "Apex Electronics Supply",
            "contact_person": "Clara Jensen",
            "email": "orders@apexelectronics.example.com",
            "phone": "+1-555-0142",
            "address": "450 Silicon Way, Austin, TX 78701",
            "payment_terms": "Net 30",
        },
        {
            "vendor_name": "Nordic Logistics & Packaging",
            "contact_person": "Henrik Lindqvist",
            "email": "supply@nordicpack.example.com",
            "phone": "+1-555-0198",
            "address": "890 Harbor Blvd, Seattle, WA 98101",
            "payment_terms": "Net 45",
        },
    ]
    suppliers_by_name: dict[str, Supplier] = {}
    for sup_data in demo_suppliers:
        existing = db.scalar(select(Supplier).where(Supplier.vendor_name == sup_data["vendor_name"]))
        if existing is None:
            sup = Supplier(**sup_data, organization_id=default_org.id, is_active=True)
            db.add(sup)
            db.flush()
            suppliers_by_name[sup.vendor_name] = sup
            created_counts["suppliers"] += 1
        else:
            if existing.organization_id is None:
                existing.organization_id = default_org.id
            suppliers_by_name[existing.vendor_name] = existing

    sup_apex = suppliers_by_name["Apex Electronics Supply"]
    sup_nordic = suppliers_by_name["Nordic Logistics & Packaging"]

    demo_products = [
        {
            "sku": "SKU-ELC-1001",
            "name": "Pro Wireless Barcode Scanner",
            "description": "2D omnidirectional handheld USB/Bluetooth warehouse scanner",
            "category": "Hardware",
            "sub_category": "Finished Goods",
            "hsn_code": "84719000",
            "gst_rate": Decimal("18.00"),
            "batch_number": "BATCH-2026-S1",
            "warehouse_bin": "WH-AMD-A1",
            "unit_price": Decimal("4490.00"),
            "cost_price": Decimal("2850.00"),
            "reorder_point": 15,
            "current_stock": 42,
            "primary_supplier_id": sup_apex.id,
            "secondary_supplier_id": sup_nordic.id,
        },
        {
            "sku": "SKU-ELC-1002",
            "name": "Thermal Shipping Label Printer",
            "description": "High-speed 4x6 direct thermal desktop label printer",
            "category": "Hardware",
            "sub_category": "Finished Goods",
            "hsn_code": "84433290",
            "gst_rate": Decimal("18.00"),
            "batch_number": "BATCH-2026-P2",
            "warehouse_bin": "WH-AMD-A2",
            "unit_price": Decimal("7990.00"),
            "cost_price": Decimal("5200.00"),
            "reorder_point": 12,
            "current_stock": 6,
            "primary_supplier_id": sup_apex.id,
            "secondary_supplier_id": sup_nordic.id,
        },
        {
            "sku": "SKU-PKG-2001",
            "name": "Heavy-Duty Corrugated Boxes (50-Pack)",
            "description": "Double-wall 18x14x12 inch shipping cartons",
            "category": "Packaging",
            "sub_category": "Consumables",
            "hsn_code": "48191010",
            "gst_rate": Decimal("12.00"),
            "batch_number": "BATCH-2026-C1",
            "warehouse_bin": "WH-SUR-B4",
            "unit_price": Decimal("1850.00"),
            "cost_price": Decimal("1120.00"),
            "reorder_point": 25,
            "current_stock": 110,
            "primary_supplier_id": sup_nordic.id,
            "secondary_supplier_id": sup_apex.id,
        },
        {
            "sku": "SKU-NET-3001",
            "name": "Industrial PoE+ 24-Port Switch",
            "description": "Managed Gigabit warehouse rackmount switch",
            "category": "Networking",
            "sub_category": "Enterprise Equipment",
            "hsn_code": "85176290",
            "gst_rate": Decimal("18.00"),
            "batch_number": "BATCH-2026-N1",
            "warehouse_bin": "WH-AMD-C1",
            "unit_price": Decimal("16500.00"),
            "cost_price": Decimal("11400.00"),
            "reorder_point": 8,
            "current_stock": 4,
            "primary_supplier_id": sup_apex.id,
            "secondary_supplier_id": None,
        },
        {
            "sku": "SKU-SAF-4001",
            "name": "ANSI High-Visibility Safety Vest",
            "description": "Class 2 breathable mesh warehouse vest with reflective strips",
            "category": "Safety Gear",
            "sub_category": "PPE Consumables",
            "hsn_code": "62113300",
            "gst_rate": Decimal("5.00"),
            "batch_number": "BATCH-2026-V3",
            "warehouse_bin": "WH-SUR-D2",
            "unit_price": Decimal("490.00"),
            "cost_price": Decimal("260.00"),
            "reorder_point": 30,
            "current_stock": 75,
            "primary_supplier_id": sup_nordic.id,
            "secondary_supplier_id": None,
        },
    ]

    products_by_sku: dict[str, Product] = {}
    manager_user = users_by_name["manager"]
    for p_data in demo_products:
        existing = db.scalar(select(Product).where(Product.sku == p_data["sku"]))
        if existing is None:
            product = Product(**p_data, organization_id=default_org.id, is_active=True)
            db.add(product)
            db.flush()
            db.add(
                StockMovement(
                    product_id=product.id,
                    user_id=manager_user.id,
                    movement_type=MovementType.INBOUND,
                    quantity=product.current_stock,
                    quantity_delta=product.current_stock,
                    stock_before=0,
                    stock_after=product.current_stock,
                    reason="Initial warehouse seed inventory",
                    reference_type="Seed",
                    reference_id=product.id,
                )
            )
            products_by_sku[product.sku] = product
            created_counts["products"] += 1
        else:
            if existing.organization_id is None:
                existing.organization_id = default_org.id
            products_by_sku[existing.sku] = existing

    # Seed multi-warehouse hubs & stock distribution
    wh_defs = [
        ("WH-AMD", "Ahmedabad Central Hub", "Ahmedabad", "Plot 18, GIDC Sanand, Ahmedabad, Gujarat 382110"),
        ("WH-SUR", "Surat Regional Hub", "Surat", "Bldg 4, Sachin Logistics Park, Surat, Gujarat 394230"),
    ]
    warehouses_by_code: dict[str, Warehouse] = {}
    for code, name, city, addr in wh_defs:
        wh = db.scalar(select(Warehouse).where(Warehouse.code == code))
        if wh is None:
            wh = Warehouse(
                organization_id=default_org.id,
                code=code,
                name=name,
                city=city,
                address=addr,
                manager_id=manager_user.id,
                is_active=True,
            )
            db.add(wh)
            db.flush()
            created_counts["warehouses"] += 1
        warehouses_by_code[code] = wh

    for sku, prod in products_by_sku.items():
        has_wh_stock = db.scalar(select(WarehouseStock.id).where(WarehouseStock.product_id == prod.id))
        if has_wh_stock is None and prod.current_stock >= 0:
            wh_code = "WH-SUR" if str(prod.warehouse_bin).startswith("WH-SUR") else "WH-AMD"
            db.add(
                WarehouseStock(
                    warehouse_id=warehouses_by_code[wh_code].id,
                    product_id=prod.id,
                    quantity=prod.current_stock,
                    bin_location=prod.warehouse_bin,
                )
            )

    po_count = db.scalar(select(func.count(PurchaseOrder.id))) or 0
    if po_count == 0:
        scanner = products_by_sku["SKU-ELC-1001"]
        boxes = products_by_sku["SKU-PKG-2001"]
        po = PurchaseOrder(
            po_number="PO-SEED-0001",
            supplier_id=sup_apex.id,
            created_by_id=users_by_name["staff"].id,
            approved_by_id=manager_user.id,
            status=PurchaseOrderStatus.RECEIVED,
            notes="Initial quarterly replenishment",
            total_amount=(scanner.cost_price * 20) + (boxes.cost_price * 30),
            ordered_at=utc_now(),
            received_at=utc_now(),
        )
        db.add(po)
        db.flush()
        db.add(
            PurchaseOrderItem(
                purchase_order_id=po.id,
                product_id=scanner.id,
                quantity_ordered=20,
                quantity_received=20,
                unit_cost=scanner.cost_price,
            )
        )
        db.add(
            PurchaseOrderItem(
                purchase_order_id=po.id,
                product_id=boxes.id,
                quantity_ordered=30,
                quantity_received=30,
                unit_cost=boxes.cost_price,
            )
        )
        created_counts["orders"] += 1

    so_count = db.scalar(select(func.count(SalesOrder.id))) or 0
    if so_count == 0:
        scanner = products_by_sku["SKU-ELC-1001"]
        vest = products_by_sku["SKU-SAF-4001"]
        so = SalesOrder(
            so_number="SO-SEED-0001",
            customer_name="Pacific Fulfillment Co.",
            customer_email="receiving@pacificfulfill.example.com",
            shipping_address="1200 Dockside Ave, Portland, OR 97209",
            created_by_id=users_by_name["staff"].id,
            approved_by_id=manager_user.id,
            status=SalesOrderStatus.DELIVERED,
            notes="Priority warehouse rollout",
            total_amount=(scanner.unit_price * 12) + (vest.unit_price * 25),
            processed_at=utc_now(),
            shipped_at=utc_now(),
            delivered_at=utc_now(),
        )
        db.add(so)
        db.flush()
        db.add(
            SalesOrderItem(
                sales_order_id=so.id,
                product_id=scanner.id,
                quantity=12,
                unit_price=scanner.unit_price,
            )
        )
        db.add(
            SalesOrderItem(
                sales_order_id=so.id,
                product_id=vest.id,
                quantity=25,
                unit_price=vest.unit_price,
            )
        )
        db.add(
            StockMovement(
                product_id=scanner.id,
                user_id=manager_user.id,
                movement_type=MovementType.OUTBOUND,
                quantity=12,
                quantity_delta=-12,
                stock_before=scanner.current_stock + 12,
                stock_after=scanner.current_stock,
                reason="Sales Order SO-SEED-0001 dispatched",
                reference_type="SalesOrder",
                reference_id=so.id,
            )
        )
        created_counts["orders"] += 1

    default_settings = [
        ("default_currency", "INR", "Display currency across valuation and orders"),
        ("company_name", "ZenoStock Logistics Pvt. Ltd.", "Organization display name"),
        ("company_gstin", "24AABCU9603R1ZM", "GSTIN printed on bills and exports"),
        ("low_stock_notifications", "enabled", "Highlight low stock warnings on dashboard"),
    ]
    for key, val, desc in default_settings:
        if db.scalar(select(SystemSetting).where(SystemSetting.key == key)) is None:
            db.add(SystemSetting(key=key, value=val, description=desc))

    db.commit()
    return created_counts


def main() -> None:
    configure_logging("INFO")
    Base.metadata.create_all(bind=get_engine())
    with get_session_factory()() as db:
        summary = seed_database(db)
        logger.info("Database seeding complete", extra={"summary": summary})
        print(f"Seed complete: {summary}")


if __name__ == "__main__":
    main()
