"""Idempotent database seeding script for ApexStock IMS.

Seeds:
- 3 test users across Admin, Manager, and Staff roles
- 2 suppliers
- 5 dummy products (including low-stock items for immediate alert visibility)
- Sample stock movements, Purchase Order, Sales Order, and default System Settings
"""

from datetime import timedelta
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
        {
            "vendor_name": "Bharat Industrial Automation",
            "contact_person": "Vikram Mehta",
            "email": "orders@bharatind.example.com",
            "phone": "+91-79-2658-4410",
            "address": "Plot 44, GIDC Phase II, Ahmedabad, Gujarat 382445",
            "payment_terms": "Net 30",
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
    sup_bharat = suppliers_by_name["Bharat Industrial Automation"]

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
            "weight_kg": Decimal("0.35"),
            "storage_requirement": "Standard Shelf",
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
            "weight_kg": Decimal("2.40"),
            "storage_requirement": "Standard Shelf",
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
            "weight_kg": Decimal("14.50"),
            "storage_requirement": "Standard Shelf",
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
            "weight_kg": Decimal("4.10"),
            "storage_requirement": "Magnetic Shielded Cell",
            "unit_price": Decimal("16500.00"),
            "cost_price": Decimal("11400.00"),
            "reorder_point": 8,
            "current_stock": 4,
            "primary_supplier_id": sup_apex.id,
            "secondary_supplier_id": sup_bharat.id,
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
            "weight_kg": Decimal("0.28"),
            "storage_requirement": "Standard Shelf",
            "unit_price": Decimal("490.00"),
            "cost_price": Decimal("260.00"),
            "reorder_point": 30,
            "current_stock": 75,
            "primary_supplier_id": sup_nordic.id,
            "secondary_supplier_id": None,
        },
        {
            "sku": "SKU-OFC-5001",
            "name": "Enterprise Inventory Tablet (11-inch Rugged)",
            "description": "Drop-resistant warehouse tablet with Wi-Fi 6 and QR camera",
            "category": "Electronics",
            "sub_category": "Mobile Devices",
            "hsn_code": "84713090",
            "gst_rate": Decimal("18.00"),
            "batch_number": "BATCH-2026-T1",
            "warehouse_bin": "WH-BLR-A3",
            "weight_kg": Decimal("0.68"),
            "storage_requirement": "Anchored Containment",
            "unit_price": Decimal("24500.00"),
            "cost_price": Decimal("17800.00"),
            "reorder_point": 10,
            "current_stock": 22,
            "primary_supplier_id": sup_apex.id,
            "secondary_supplier_id": sup_bharat.id,
        },
        {
            "sku": "SKU-LOG-6001",
            "name": "Hydraulic Steel Pallet Jack (2500 kg)",
            "description": "Heavy-duty polyurethane wheel warehouse pallet truck",
            "category": "Logistics",
            "sub_category": "Heavy Equipment",
            "hsn_code": "84279000",
            "gst_rate": Decimal("18.00"),
            "batch_number": "BATCH-2026-H1",
            "warehouse_bin": "WH-AMD-F1",
            "weight_kg": Decimal("68.00"),
            "storage_requirement": "Anchored Containment",
            "unit_price": Decimal("22800.00"),
            "cost_price": Decimal("16200.00"),
            "reorder_point": 4,
            "current_stock": 9,
            "primary_supplier_id": sup_bharat.id,
            "secondary_supplier_id": None,
        },
        {
            "sku": "SKU-PKG-2002",
            "name": "Direct Thermal Barcode Rolls (1000 Labels/Roll)",
            "description": "Weatherproof adhesive 4x2 inch SKU & QR shelf label rolls",
            "category": "Packaging",
            "sub_category": "Consumables",
            "hsn_code": "48211020",
            "gst_rate": Decimal("12.00"),
            "batch_number": "BATCH-2026-L4",
            "warehouse_bin": "WH-SUR-B1",
            "weight_kg": Decimal("0.90"),
            "storage_requirement": "Standard Shelf",
            "unit_price": Decimal("650.00"),
            "cost_price": Decimal("380.00"),
            "reorder_point": 20,
            "current_stock": 85,
            "primary_supplier_id": sup_nordic.id,
            "secondary_supplier_id": None,
        },
        {
            "sku": "SKU-ELC-1003",
            "name": "Precision IoT Cold-Chain Temp Sensor",
            "description": "Bluetooth & LoRaWAN telemetry node for climate storage zones",
            "category": "Electronics",
            "sub_category": "Telemetry",
            "hsn_code": "90251990",
            "gst_rate": Decimal("18.00"),
            "batch_number": "BATCH-2026-C3",
            "warehouse_bin": "WH-BOM-T2",
            "weight_kg": Decimal("0.18"),
            "storage_requirement": "Climate Controlled",
            "unit_price": Decimal("5400.00"),
            "cost_price": Decimal("3400.00"),
            "reorder_point": 12,
            "current_stock": 5,
            "primary_supplier_id": sup_bharat.id,
            "secondary_supplier_id": sup_apex.id,
        },
        {
            "sku": "SKU-LOG-6002",
            "name": "ESD Anti-Static Component Crates (Set of 10)",
            "description": "Conductive stackable storage bins for sensitive electronics",
            "category": "Logistics",
            "sub_category": "Storage Bins",
            "hsn_code": "39231090",
            "gst_rate": Decimal("18.00"),
            "batch_number": "BATCH-2026-E2",
            "warehouse_bin": "WH-BLR-C2",
            "weight_kg": Decimal("8.20"),
            "storage_requirement": "Magnetic Shielded Cell",
            "unit_price": Decimal("4200.00"),
            "cost_price": Decimal("2750.00"),
            "reorder_point": 10,
            "current_stock": 34,
            "primary_supplier_id": sup_bharat.id,
            "secondary_supplier_id": sup_nordic.id,
        },
        {
            "sku": "SKU-SAF-4002",
            "name": "Steel Toe Safety Work Boots (Pair)",
            "description": "Oil-resistant anti-slip warehouse safety footwear",
            "category": "Safety Gear",
            "sub_category": "PPE Equipment",
            "hsn_code": "64034000",
            "gst_rate": Decimal("12.00"),
            "batch_number": "BATCH-2026-B1",
            "warehouse_bin": "WH-SUR-D4",
            "weight_kg": Decimal("1.45"),
            "storage_requirement": "Standard Shelf",
            "unit_price": Decimal("2190.00"),
            "cost_price": Decimal("1350.00"),
            "reorder_point": 15,
            "current_stock": 28,
            "primary_supplier_id": sup_bharat.id,
            "secondary_supplier_id": None,
        },
        {
            "sku": "SKU-NET-3002",
            "name": "Dual-Band Ceiling Access Point (Wi-Fi 6)",
            "description": "Long-range enterprise warehouse wireless access point",
            "category": "Networking",
            "sub_category": "Enterprise Equipment",
            "hsn_code": "85176290",
            "gst_rate": Decimal("18.00"),
            "batch_number": "BATCH-2026-W6",
            "warehouse_bin": "WH-AMD-C3",
            "weight_kg": Decimal("1.10"),
            "storage_requirement": "Standard Shelf",
            "unit_price": Decimal("11200.00"),
            "cost_price": Decimal("7600.00"),
            "reorder_point": 8,
            "current_stock": 14,
            "primary_supplier_id": sup_apex.id,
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
        ("WH-AMD", "Ahmedabad Central Hub", "Ahmedabad", "Plot 18, GIDC Sanand, Ahmedabad, Gujarat 382110", "Standard Shelves", 1500),
        ("WH-SUR", "Surat Regional Hub", "Surat", "Bldg 4, Sachin Logistics Park, Surat, Gujarat 394230", "Standard Shelves", 1200),
        ("WH-BOM", "Mumbai Cold & Anchored Vault", "Mumbai", "Unit 9, Bhiwandi Smart Hub, Maharashtra 421302", "Anchored Containment", 600),
        ("WH-BLR", "Bengaluru Tech Fulfillment Zone", "Bengaluru", "Whitefield Industrial Corridor, Karnataka 560066", "Magnetic Shielded Cell", 800),
    ]
    warehouses_by_code: dict[str, Warehouse] = {}
    for code, name, city, addr, ztype, cap in wh_defs:
        wh = db.scalar(select(Warehouse).where(Warehouse.code == code))
        if wh is None:
            wh = Warehouse(
                organization_id=default_org.id,
                code=code,
                name=name,
                city=city,
                address=addr,
                zone_type=ztype,
                capacity_units=cap,
                manager_id=manager_user.id,
                is_active=True,
            )
            db.add(wh)
            db.flush()
            created_counts["warehouses"] += 1
        else:
            wh.zone_type = ztype
            wh.capacity_units = cap
        warehouses_by_code[code] = wh

    for sku, prod in products_by_sku.items():
        has_wh_stock = db.scalar(select(WarehouseStock.id).where(WarehouseStock.product_id == prod.id))
        if has_wh_stock is None and prod.current_stock >= 0:
            wh_code = "WH-AMD"
            for candidate in ("WH-SUR", "WH-BOM", "WH-BLR"):
                if str(prod.warehouse_bin).startswith(candidate):
                    wh_code = candidate
                    break
            db.add(
                WarehouseStock(
                    warehouse_id=warehouses_by_code[wh_code].id,
                    product_id=prod.id,
                    quantity=prod.current_stock,
                    bin_location=prod.warehouse_bin,
                )
            )

    # Seed historical multi-month Purchase Orders & Sales Orders so analytics charts populate across months
    now = utc_now()
    historical_po_specs = [
        ("PO-SEED-0001", 0, "SKU-ELC-1001", 20, "SKU-PKG-2001", 30, sup_apex.id),
        ("PO-HIST-2611", 32, "SKU-OFC-5001", 8, "SKU-NET-3002", 10, sup_apex.id),
        ("PO-HIST-2610", 63, "SKU-LOG-6001", 5, "SKU-PKG-2002", 40, sup_bharat.id),
        ("PO-HIST-2609", 94, "SKU-SAF-4002", 20, "SKU-LOG-6002", 12, sup_nordic.id),
        ("PO-HIST-2608", 125, "SKU-ELC-1003", 10, "SKU-ELC-1002", 8, sup_bharat.id),
    ]
    for po_num, days_ago, sku_a, qty_a, sku_b, qty_b, sup_id in historical_po_specs:
        if db.scalar(select(PurchaseOrder.id).where(PurchaseOrder.po_number == po_num)) is None:
            pa = products_by_sku[sku_a]
            pb = products_by_sku[sku_b]
            dt = now - timedelta(days=days_ago)
            po = PurchaseOrder(
                po_number=po_num,
                supplier_id=sup_id,
                created_by_id=users_by_name["staff"].id,
                approved_by_id=manager_user.id,
                status=PurchaseOrderStatus.RECEIVED,
                notes="Scheduled inventory replenishment",
                total_amount=(pa.cost_price * qty_a) + (pb.cost_price * qty_b),
                ordered_at=dt,
                received_at=dt,
                created_at=dt,
            )
            db.add(po)
            db.flush()
            db.add(PurchaseOrderItem(purchase_order_id=po.id, product_id=pa.id, quantity_ordered=qty_a, quantity_received=qty_a, unit_cost=pa.cost_price))
            db.add(PurchaseOrderItem(purchase_order_id=po.id, product_id=pb.id, quantity_ordered=qty_b, quantity_received=qty_b, unit_cost=pb.cost_price))
            created_counts["orders"] += 1

    historical_so_specs = [
        ("SO-SEED-0001", 0, "Pacific Fulfillment Co.", "SKU-ELC-1001", 12, "SKU-SAF-4001", 25),
        ("SO-HIST-2611", 31, "Reliance Retail Logistics", "SKU-OFC-5001", 7, "SKU-NET-3002", 6),
        ("SO-HIST-2610", 62, "Western Freight Supply", "SKU-LOG-6001", 4, "SKU-PKG-2001", 35),
        ("SO-HIST-2609", 93, "Gujarat Pharma Coldchain", "SKU-ELC-1003", 9, "SKU-LOG-6002", 14),
        ("SO-HIST-2608", 124, "Deccan Distribution Hub", "SKU-SAF-4002", 18, "SKU-ELC-1002", 7),
    ]
    for so_num, days_ago, cust, sku_a, qty_a, sku_b, qty_b in historical_so_specs:
        if db.scalar(select(SalesOrder.id).where(SalesOrder.so_number == so_num)) is None:
            pa = products_by_sku[sku_a]
            pb = products_by_sku[sku_b]
            dt = now - timedelta(days=days_ago)
            so = SalesOrder(
                so_number=so_num,
                customer_name=cust,
                customer_email=f"orders@{cust.split()[0].lower()}.example.com",
                shipping_address="Industrial Estate, Ahmedabad, Gujarat 380015",
                created_by_id=users_by_name["staff"].id,
                approved_by_id=manager_user.id,
                status=SalesOrderStatus.DELIVERED,
                notes="Commercial fulfillment order",
                total_amount=(pa.unit_price * qty_a) + (pb.unit_price * qty_b),
                processed_at=dt,
                shipped_at=dt,
                delivered_at=dt,
                created_at=dt,
            )
            db.add(so)
            db.flush()
            db.add(SalesOrderItem(sales_order_id=so.id, product_id=pa.id, quantity=qty_a, unit_price=pa.unit_price))
            db.add(SalesOrderItem(sales_order_id=so.id, product_id=pb.id, quantity=qty_b, unit_price=pb.unit_price))
            if so_num == "SO-SEED-0001":
                db.add(
                    StockMovement(
                        product_id=pa.id,
                        user_id=manager_user.id,
                        movement_type=MovementType.OUTBOUND,
                        quantity=qty_a,
                        quantity_delta=-qty_a,
                        stock_before=pa.current_stock + qty_a,
                        stock_after=pa.current_stock,
                        reason=f"Sales Order {so_num} dispatched",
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
        ("weight_unit", "kg", "Default item weight measurement unit (kg, lbs, g)"),
        ("low_stock_threshold_pct", "100", "Trigger low-stock alert when stock hits % of reorder point"),
    ]
    for key, val, desc in default_settings:
        existing_set = db.scalar(select(SystemSetting).where(SystemSetting.key == key))
        if existing_set is None:
            db.add(SystemSetting(key=key, value=val, description=desc))
        elif key == "company_name" and "ApexStock" in existing_set.value:
            existing_set.value = "ZenoStock Logistics Pvt. Ltd."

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
