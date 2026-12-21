import os
import sys
import struct
import zlib
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

# Ensure the working directory is in python path
sys.path.insert(0, os.path.abspath(os.path.dirname(__file__) + '/..'))

from app import app
from extensions import db
from models import User, Product, ServiceHistory, VendorReview


def _make_sample_png(rgb=(37, 99, 235), width=160, height=120):
    """Build a valid minimal RGB PNG image using Python stdlib only."""
    r, g, b = rgb
    row = b'\x00' + bytes([r, g, b]) * width
    raw_data = row * height

    def chunk(chunk_type, data):
        c = chunk_type + data
        return struct.pack('!I', len(data)) + c + struct.pack('!I', zlib.crc32(c) & 0xffffffff)

    ihdr = struct.pack('!IIBBBBB', width, height, 8, 2, 0, 0, 0)
    idat = zlib.compress(raw_data, level=6)
    return (
        b'\x89PNG\r\n\x1a\n'
        + chunk(b'IHDR', ihdr)
        + chunk(b'IDAT', idat)
        + chunk(b'IEND', b'')
    )


def _make_sample_pdf(title_line, detail_line):
    """Build a minimal valid single-page PDF document."""
    safe_title = title_line.replace('(', '[').replace(')', ']')
    safe_detail = detail_line.replace('(', '[').replace(')', ']')
    stream = (
        f"BT\n/F1 16 Tf\n50 740 Td\n({safe_title}) Tj\n"
        f"/F1 11 Tf\n0 -28 Td\n({safe_detail}) Tj\nET\n"
    ).encode('latin-1', errors='replace')

    objs = [
        b"1 0 obj\n<< /Type /Catalog /Pages 2 0 R >>\nendobj\n",
        b"2 0 obj\n<< /Type /Pages /Kids [3 0 R] /Count 1 >>\nendobj\n",
        b"3 0 obj\n<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >>\nendobj\n",
        f"4 0 obj\n<< /Length {len(stream)} >>\nstream\n".encode('ascii') + stream + b"endstream\nendobj\n",
        b"5 0 obj\n<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>\nendobj\n",
    ]
    out = bytearray(b"%PDF-1.4\n")
    offsets = []
    for obj in objs:
        offsets.append(len(out))
        out.extend(obj)
    xref_pos = len(out)
    out.extend(f"xref\n0 {len(objs) + 1}\n0000000000 65535 f \n".encode('ascii'))
    for off in offsets:
        out.extend(f"{off:010d} 00000 n \n".encode('ascii'))
    out.extend(
        f"trailer\n<< /Size {len(objs) + 1} /Root 1 0 R >>\nstartxref\n{xref_pos}\n%%EOF\n".encode('ascii')
    )
    return bytes(out)


def _ensure_file(upload_dir: Path, filename: str, payload: bytes) -> str:
    upload_dir.mkdir(parents=True, exist_ok=True)
    target = upload_dir / filename
    if not target.exists():
        target.write_bytes(payload)
    return filename


def _upsert_user(email, password, **attrs):
    user = User.query.filter_by(email=email).first()
    if not user:
        user = User(email=email, **attrs)
        user.set_password(password)
        db.session.add(user)
    else:
        for k, v in attrs.items():
            setattr(user, k, v)
        user.set_password(password)
    return user


def seed_database():
    with app.app_context():
        print("Seeding WarrantyVault demo database (Admin, 5 Customers, 5 Vendors, Products, Services, Reviews)...")
        upload_dir = Path(app.config.get('UPLOAD_FOLDER', 'uploads'))

        # 1. Admin User
        admin = _upsert_user(
            "admin@gmail.com",
            "admin@123",
            name="Naveen Kumar",
            phone="+91 98480 00001",
            address="WarrantyVault HQ, Guntur, Andhra Pradesh",
            role="admin",
            is_vendor_approved=True,
            business_name="WarrantyVault HQ",
        )

        # 2. Five Realistic Indian Customers
        customer_specs = [
            ("customer1@gmail.com", "Rajesh Sharma", "+91 98480 10001", "Flat 302, Brodipet 4th Lane, Guntur, AP 522002"),
            ("customer2@gmail.com", "Priya Nair", "+91 98480 10002", "Door 14-2-8, Benz Circle, Vijayawada, AP 520010"),
            ("customer3@gmail.com", "Arjun Reddy", "+91 98480 10003", "Plot 45, Madhapur Image Gardens, Hyderabad, TS 500081"),
            ("customer4@gmail.com", "Sneha Patel", "+91 98480 10004", "2nd Cross, Lakshmipuram, Guntur, AP 522007"),
            ("customer5@gmail.com", "Karthik Varma", "+91 98480 10005", "18-4-22, Patamata Lanka, Vijayawada, AP 520010"),
        ]
        customers = [
            _upsert_user(email, "customer@123", name=name, phone=phone, address=addr, role="customer", is_vendor_approved=False)
            for email, name, phone, addr in customer_specs
        ]

        # 3. Five Approved Vendors
        vendor_specs = [
            (
                "vendor1@gmail.com", "Suresh Babu", "Apex Electronics", "+91 98480 22334",
                "Main Road, Peruripadu, Guntur, AP 522414",
                16.3067, 80.4365,
                "TV / Display, Refrigerator, Washing Machine / Dryer, Air Conditioner",
                True, True,
            ),
            (
                "vendor2@gmail.com", "Venkat Rao", "Sri Sai Cooling Solutions", "+91 98481 33445",
                "MG Road, Labbipet, Vijayawada, AP 520010",
                16.5062, 80.6480,
                "Air Conditioner, Refrigerator, Water Purifier / RO",
                True, True,
            ),
            (
                "vendor3@gmail.com", "Ananya Krishnan", "TechCare Service Hub", "+91 98482 44556",
                "Ameerpet Main Road, Hyderabad, TS 500016",
                17.4375, 78.4482,
                "Laptop / Computer, Mobile Phone / Smartphone, TV / Display",
                False, True,
            ),
            (
                "vendor4@gmail.com", "Ramesh Chowdary", "Metro Appliances", "+91 98483 55667",
                "Arundelpet 6th Line, Guntur, AP 522002",
                16.3008, 80.4428,
                "Washing Machine / Dryer, Refrigerator, Microwave / Oven",
                True, False,
            ),
            (
                "vendor5@gmail.com", "Deepak Joshi", "SmartFix Repairs", "+91 98484 66778",
                "KPHB Phase 3, Kukatpally, Hyderabad, TS 500072",
                17.4948, 78.3996,
                "Mobile Phone / Smartphone, Water Purifier / RO, Air Conditioner",
                True, True,
            ),
        ]
        vendors = []
        for email, name, biz, phone, addr, lat, lng, cats, doorstep, oow in vendor_specs:
            vendors.append(
                _upsert_user(
                    email,
                    "vendor@123",
                    name=name,
                    business_name=biz,
                    phone=phone,
                    address=addr,
                    latitude=lat,
                    longitude=lng,
                    maps_url=f"https://www.google.com/maps?q={lat},{lng}",
                    service_categories=cats,
                    offers_doorstep=doorstep,
                    accepts_out_of_warranty=oow,
                    role="vendor",
                    is_vendor_approved=True,
                )
            )

        db.session.commit()

        today = date.today()
        # Offset helper so we get Active, Expiring Soon (<=30 days), and Expired reliably
        # (cust_idx, vendor_idx, product_name, brand, category, model, serial, inv, days_until_expiry, warranty_months, price, color_rgb)
        product_specs = [
            (0, 0, "Sony Bravia 55\" 4K Smart TV", "Sony", "TV / Display", "KD-55X75L", "DEMO-SN-1001", "INV-DEMO-1001", 240, 24, 62990.0, (37, 99, 235)),
            (0, 1, "LG Dual Inverter Split AC 1.5T", "LG", "Air Conditioner", "PS-Q19YNZE", "DEMO-SN-1002", "INV-DEMO-1002", 18, 12, 41500.0, (14, 165, 233)),
            (0, 3, "Bosch 7kg Front Load Washer", "Bosch", "Washing Machine / Dryer", "WAJ2416SIN", "DEMO-SN-1003", "INV-DEMO-1003", -45, 24, 34990.0, (79, 70, 229)),
            (1, 0, "Samsung Frost-Free Refrigerator 324L", "Samsung", "Refrigerator", "RT34C4522S8", "DEMO-SN-1004", "INV-DEMO-1004", 310, 24, 36490.0, (16, 185, 129)),
            (1, 2, "Dell Inspiron 15 Laptop", "Dell", "Laptop / Computer", "INSP-3530", "DEMO-SN-1005", "INV-DEMO-1005", 12, 12, 58900.0, (51, 65, 85)),
            (1, 4, "Aquaguard Aura RO+UV Purifier", "Eureka Forbes", "Water Purifier / RO", "AURA-RO-24", "DEMO-SN-1006", "INV-DEMO-1006", 190, 12, 15999.0, (6, 182, 212)),
            (2, 2, "Apple MacBook Air M2", "Apple", "Laptop / Computer", "A2681", "DEMO-SN-1007", "INV-DEMO-1007", 280, 12, 99900.0, (71, 85, 105)),
            (2, 4, "OnePlus 12R 5G Smartphone", "OnePlus", "Mobile Phone / Smartphone", "CPH2585", "DEMO-SN-1008", "INV-DEMO-1008", 22, 12, 39999.0, (220, 38, 38)),
            (2, 1, "Daikin 1.5 Ton Inverter AC", "Daikin", "Air Conditioner", "MTKM50U", "DEMO-SN-1009", "INV-DEMO-1009", -90, 12, 44990.0, (2, 132, 199)),
            (3, 0, "Whirlpool 265L Double Door Fridge", "Whirlpool", "Refrigerator", "IF-INV-278", "DEMO-SN-1010", "INV-DEMO-1010", 145, 24, 28900.0, (37, 99, 235)),
            (3, 3, "IFB 8kg Senator Washing Machine", "IFB", "Washing Machine / Dryer", "SENATOR-MXN", "DEMO-SN-1011", "INV-DEMO-1011", 8, 24, 38490.0, (99, 102, 241)),
            (3, 4, "Samsung Galaxy S24 Smartphone", "Samsung", "Mobile Phone / Smartphone", "SM-S921B", "DEMO-SN-1012", "INV-DEMO-1012", 265, 12, 74999.0, (15, 23, 42)),
            (4, 1, "Voltas 1.5T 5-Star Split AC", "Voltas", "Air Conditioner", "185V-VECTRA", "DEMO-SN-1013", "INV-DEMO-1013", 120, 12, 37990.0, (14, 116, 144)),
            (4, 2, "HP Pavilion 14 OLED Laptop", "HP", "Laptop / Computer", "14-eh0024TU", "DEMO-SN-1014", "INV-DEMO-1014", -30, 12, 68500.0, (30, 64, 175)),
            (4, 0, "TCL 50\" QLED Smart TV", "TCL", "TV / Display", "50C645", "DEMO-SN-1015", "INV-DEMO-1015", 205, 24, 38990.0, (29, 78, 216)),
            (0, 4, "Kent Grand+ RO Water Purifier", "Kent", "Water Purifier / RO", "11099-GP", "DEMO-SN-1016", "INV-DEMO-1016", 95, 12, 18499.0, (8, 145, 178)),
            (1, 3, "LG 28L Convection Microwave", "LG", "Microwave / Oven", "MC2886BRUM", "DEMO-SN-1017", "INV-DEMO-1017", -120, 12, 16990.0, (124, 58, 237)),
            (2, 0, "Samsung 65\" Crystal UHD TV", "Samsung", "TV / Display", "UA65CU8000", "DEMO-SN-1018", "INV-DEMO-1018", 400, 24, 79990.0, (37, 99, 235)),
        ]

        products = []
        for idx, spec in enumerate(product_specs, start=1):
            c_idx, v_idx, pname, brand, cat, model, serial, inv_no, days_left, w_months, price, rgb = spec
            cust = customers[c_idx]
            vend = vendors[v_idx]

            expiry_date = today + timedelta(days=days_left)
            purchase_date = expiry_date - timedelta(days=w_months * 30)

            inv_filename = _ensure_file(
                upload_dir,
                f"demo_invoice_{idx}.pdf",
                _make_sample_pdf(
                    f"WarrantyVault Tax Invoice - {inv_no}",
                    f"Product: {pname} | Dealer: {vend.business_name} | Customer: {cust.name}",
                ),
            )
            img_filename = _ensure_file(
                upload_dir,
                f"demo_product_{idx}.png",
                _make_sample_png(rgb=rgb),
            )

            prod = Product.query.filter_by(serial_number=serial).first()
            if not prod:
                prod = Product(
                    user_id=cust.id,
                    vendor_id=vend.id,
                    product_name=pname,
                    brand=brand,
                    category=cat,
                    model_number=model,
                    serial_number=serial,
                    invoice_number=inv_no,
                    purchase_date=purchase_date,
                    warranty_months=w_months,
                    warranty_expiry_date=expiry_date,
                    purchase_price=price,
                    dealer_name=vend.business_name,
                    dealer_phone=vend.phone,
                    service_centre=vend.address,
                    service_phone=vend.phone,
                    invoice_document=inv_filename,
                    product_image=img_filename,
                    notes=f"Purchased from {vend.business_name}. Demo seed record.",
                )
                db.session.add(prod)
            else:
                prod.user_id = cust.id
                prod.vendor_id = vend.id
                prod.product_name = pname
                prod.brand = brand
                prod.category = cat
                prod.model_number = model
                prod.invoice_number = inv_no
                prod.purchase_date = purchase_date
                prod.warranty_months = w_months
                prod.warranty_expiry_date = expiry_date
                prod.purchase_price = price
                prod.dealer_name = vend.business_name
                prod.dealer_phone = vend.phone
                prod.invoice_document = inv_filename
                prod.product_image = img_filename
            products.append(prod)

        db.session.commit()

        # 4. Eighteen ServiceHistory records (with proof docs on Completed items)
        service_specs = [
            (0, -40, "doorstep", "11:00 AM - 01:00 PM", "HDMI ARC audio sync flicker", "Display / Screen", "Updated mainboard firmware", "None", "Raju Verma", 0.0, "Completed", "Covered under active TV warranty."),
            (1, -55, "doorstep", "09:00 AM - 11:00 AM", "AC not cooling properly in afternoon", "Cooling", "Low refrigerant pressure detected", "R32 Gas Top-up", "Kiran Rao", 1800.0, "Completed", "Tested cooling output at 8C."),
            (1, -10, "doorstep", "02:00 PM - 04:00 PM", "AC not cooling again and indoor unit dripping", "Cooling", "Condenser valve leak suspected", "Flare Nut Replacement", "Kiran Rao", 1200.0, "In Progress", "Second cooling visit scheduled."),
            (2, -18, "doorstep", "04:00 PM - 06:00 PM", "Spin cycle vibration and loud bearing noise", "Mechanical / Noise", "Worn drum shock absorber", "2x Drum Dampers", "Mahesh Babu", 2650.0, "Completed", "Out of warranty paid service."),
            (3, -30, "doorstep", "11:00 AM - 01:00 PM", "Freezer frosting buildup near fan", "Cooling", "Defrost thermostat faulty", "Bimetal Thermostat", "Srinivas K", 950.0, "Completed", "Customer verified cooling."),
            (4, 2, "in_shop", "02:00 PM - 04:00 PM", "Keyboard backlight flickering and hinge loose", "Mechanical / Noise", None, None, "Ananya Tech", 0.0, "Pending", "Customer drop-off booked."),
            (5, -14, "doorstep", "09:00 AM - 11:00 AM", "Annual RO membrane and sediment filter replacement", "Drainage / Leak", "TDS above 180 ppm", "RO Membrane + Carbon Filter", "Harish N", 2400.0, "Completed", "TDS reduced to 42 ppm."),
            (6, -25, "in_shop", "11:00 AM - 01:00 PM", "USB-C port intermittent charging", "Power / Electrical", "Port dust & loose solder", "USB-C Daughterboard", "Ananya Tech", 4500.0, "Completed", "Tested 65W PD charging."),
            (7, 1, "in_shop", "04:00 PM - 06:00 PM", "Rapid battery drain after OS update", "Power / Electrical", None, None, "Deepak J", 0.0, "Pending", "Scheduled diagnostic check."),
            (8, -60, "doorstep", "09:00 AM - 11:00 AM", "Outdoor compressor fan jammed", "Mechanical / Noise", "Capacitor burnt out", "36uF Run Capacitor", "Prakash V", 1450.0, "Completed", "Replaced capacitor and cleaned coil."),
            (9, -12, "doorstep", "02:00 PM - 04:00 PM", "Door gasket not sealing tightly", "Cooling", "Rubber gasket hardened", "Magnetic Door Gasket", "Suresh Tech", 1350.0, "In Progress", "Part ordered from warehouse."),
            (10, -5, "doorstep", "11:00 AM - 01:00 PM", "Water drain pump blockage error E2", "Drainage / Leak", "Coin trapped in drain trap", "Drain Filter Cleaning", "Ramesh C", 600.0, "Completed", "Cleared trap and ran test wash."),
            (11, -3, "in_shop", "04:00 PM - 06:00 PM", "Screen guard bubbling and speaker dust cleanup", "Display / Screen", "Speaker mesh clogged", "Ultrasonic Mesh Clean", "Deepak J", 400.0, "Completed", "Audio restored."),
            (12, 3, "doorstep", "09:00 AM - 11:00 AM", "Pre-summer jet pump AC servicing", "Cooling", None, None, "Venkat Tech", 799.0, "Pending", "Doorstep booking confirmed."),
            (13, -35, "in_shop", "11:00 AM - 01:00 PM", "Battery overheating during video calls", "Power / Electrical", "Swollen battery cell", "HP 3-Cell OEM Battery", "Ananya Tech", 5200.0, "Completed", "Thermal test passed."),
            (14, -8, "doorstep", "02:00 PM - 04:00 PM", "Wi-Fi module disconnecting randomly", "Software / Connectivity", "Router channel conflict + firmware patch", "None", "Suresh Tech", 0.0, "Completed", "Updated firmware v4.2."),
            (15, -22, "doorstep", "04:00 PM - 06:00 PM", "Minor water leak from inlet valve", "Drainage / Leak", "O-ring washer worn out", "Inlet Elbow + Washer", "Deepak J", 350.0, "Completed", "Leak check verified."),
            (16, -7, "in_shop", "11:00 AM - 01:00 PM", "Turntable motor not rotating during convection", "Mechanical / Noise", "Turntable synchronous motor failure", "Turntable Motor 230V", "Ramesh C", 1150.0, "Completed", "Tested heating and spin."),
        ]

        for s_idx, spec in enumerate(service_specs, start=1):
            p_idx, day_offset, stype, slot, issue, cat, diag, parts, tech, cost, status, remarks = spec
            prod = products[p_idx]
            sdate = today + timedelta(days=day_offset)
            cust = db.session.get(User, prod.user_id)
            proof_file = None
            signed = False
            if status == "Completed":
                proof_file = _ensure_file(
                    upload_dir,
                    f"demo_proof_{s_idx}.pdf",
                    _make_sample_pdf(
                        f"Signed Service Completion Proof #{s_idx}",
                        f"Product: {prod.product_name} | Technician: {tech} | Status: {status}",
                    ),
                )
                signed = True

            existing_sh = ServiceHistory.query.filter_by(product_id=prod.id, issue=issue).first()
            if not existing_sh:
                sh = ServiceHistory(
                    product_id=prod.id,
                    vendor_id=prod.vendor_id,
                    service_date=sdate,
                    issue=issue,
                    complaint_category=cat,
                    diagnosis=diag,
                    spare_parts=parts,
                    technician=tech,
                    repair_cost=cost,
                    status=status,
                    remarks=remarks,
                    service_type=stype,
                    scheduled_slot=f"{sdate.strftime('%Y-%m-%d')} {slot}",
                    customer_address=cust.address if (stype == "doorstep" and cust) else None,
                    proof_document_path=proof_file,
                    signed_by_customer=signed,
                )
                db.session.add(sh)

        db.session.commit()

        # 5. Twelve VendorReviews across all 5 Vendors
        review_specs = [
            (0, 0, 5, "Prompt doorstep TV setup and transparent firmware check. Highly recommended!", "Thank you Rajesh! Glad our technician resolved the HDMI sync quickly."),
            (0, 1, 5, "Samsung fridge delivery and installation were smooth and punctual.", "Appreciate your feedback Priya! Reach out anytime."),
            (0, 3, 4, "Good product support and quick response on warranty registration.", "Thanks Sneha for choosing Apex Electronics."),
            (1, 0, 4, "Quick gas top-up for our LG AC, technician came inside the scheduled slot.", "Thank you! Let us know if the cooling valve needs a follow-up check."),
            (1, 2, 5, "Clean outdoor compressor repair in Vijayawada/Hyderabad branch coordination.", "Always happy to help, Arjun!"),
            (2, 1, 5, "Dell hinge and keyboard check was straightforward and honest.", "Thanks Priya!"),
            (2, 2, 5, "MacBook USB-C charging fix completed in one day at Ameerpet hub.", "Glad your MacBook is running smoothly again!"),
            (2, 4, 4, "Good diagnostic service, though parking near the shop was tight.", "Thanks Karthik, we are arranging dedicated customer parking slots."),
            (3, 0, 4, "Bosch washer damper replacement worked well, noise is completely gone.", "Thank you Rajesh!"),
            (3, 3, 5, "IFB drain pump clean-up was super quick and affordable.", "Pleasure serving you, Sneha!"),
            (4, 1, 5, "Aquaguard RO filter swap was neat with zero mess in the kitchen.", "Thank you Priya for trusting SmartFix Repairs!"),
            (4, 0, 4, "Kent inlet valve leak fixed in 20 minutes.", None),
        ]

        for v_idx, c_idx, rating, comment, reply in review_specs:
            vend = vendors[v_idx]
            cust = customers[c_idx]
            existing_rev = VendorReview.query.filter_by(
                vendor_id=vend.id, customer_id=cust.id, comment=comment
            ).first()
            if not existing_rev:
                rev = VendorReview(
                    vendor_id=vend.id,
                    customer_id=cust.id,
                    rating=rating,
                    comment=comment,
                    vendor_reply=reply,
                    replied_at=datetime.now(timezone.utc) if reply else None,
                )
                db.session.add(rev)

        db.session.commit()
        print("Demo seed complete:")
        print("  Admin:    admin@gmail.com / admin@123")
        print("  Customer: customer1@gmail.com .. customer5@gmail.com / customer@123")
        print("  Vendor:   vendor1@gmail.com .. vendor5@gmail.com / vendor@123")


if __name__ == "__main__":
    seed_database()
