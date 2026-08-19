import os, io, sqlite3, uuid
from datetime import datetime, date
import pandas as pd
import streamlit as st
import qrcode
try:
    import cv2
except Exception:
    cv2 = None

DB_PATH = os.getenv("W2W_DB_PATH", "waste2wallet.db")
WARDS = [f"Ward {i}" for i in range(1, 9)]
REWARDS = [
    ("Water Bill Discount Coupon", "A monthly household utility incentive.", 100),
    ("Local Green Store Voucher", "Use at participating neighbourhood stores.", 100),
]

st.set_page_config(
    page_title="Waste2Wallet",
    page_icon="♻️",
    layout="wide",
    initial_sidebar_state="expanded",
)

# -----------------------------------------------------------------------------
# DATABASE
# -----------------------------------------------------------------------------
def conn():
    c = sqlite3.connect(DB_PATH, check_same_thread=False)
    c.row_factory = sqlite3.Row
    return c


def q(sql, params=(), fetch=False, many=False):
    with conn() as c:
        cur = c.cursor()
        if many:
            cur.executemany(sql, params)
        else:
            cur.execute(sql, params)
        rows = cur.fetchall() if fetch else None
        c.commit()
        return rows


def init_db():
    q("""CREATE TABLE IF NOT EXISTS households(
        id TEXT PRIMARY KEY, owner TEXT NOT NULL, phone TEXT, address TEXT, ward TEXT,
        created_at TEXT DEFAULT CURRENT_TIMESTAMP)""")
    q("""CREATE TABLE IF NOT EXISTS members(
        id TEXT PRIMARY KEY, household_id TEXT, name TEXT, phone TEXT,
        FOREIGN KEY(household_id) REFERENCES households(id))""")
    q("""CREATE TABLE IF NOT EXISTS collectors(
        id TEXT PRIMARY KEY, name TEXT, ward TEXT)""")
    q("""CREATE TABLE IF NOT EXISTS collections(
        id TEXT PRIMARY KEY, household_id TEXT, collector_id TEXT, collection_date TEXT,
        collected INTEGER, segregation TEXT, notes TEXT, created_at TEXT,
        FOREIGN KEY(household_id) REFERENCES households(id))""")
    q("""CREATE TABLE IF NOT EXISTS points_transactions(
        id TEXT PRIMARY KEY, household_id TEXT, activity TEXT, points INTEGER,
        collection_id TEXT, created_at TEXT, description TEXT)""")
    q("""CREATE TABLE IF NOT EXISTS complaints(
        id TEXT PRIMARY KEY, household_id TEXT, category TEXT, description TEXT,
        location TEXT, photo_name TEXT, status TEXT, created_at TEXT)""")
    q("""CREATE TABLE IF NOT EXISTS dumping_reports(
        id TEXT PRIMARY KEY, reporter_household_id TEXT, location TEXT,
        description TEXT, photo_name TEXT, status TEXT, created_at TEXT)""")
    q("""CREATE TABLE IF NOT EXISTS recyclable_items(
        id TEXT PRIMARY KEY, household_id TEXT, category TEXT, condition TEXT,
        description TEXT, location TEXT, status TEXT, created_at TEXT)""")
    q("""CREATE TABLE IF NOT EXISTS rewards(
        id TEXT PRIMARY KEY, name TEXT, description TEXT, points_required INTEGER, active INTEGER)""")
    q("""CREATE TABLE IF NOT EXISTS redemptions(
        id TEXT PRIMARY KEY, household_id TEXT, reward_id TEXT, points_used INTEGER,
        redemption_date TEXT, status TEXT)""")

    if not q("SELECT id FROM households LIMIT 1", fetch=True):
        initial_households = [
            ("HH-1001", "Green Household", "9999999999", "12 Green Street", "Ward 1"),
            ("HH-1002", "Priya Household", "9888888888", "24 Lake Road", "Ward 1"),
            ("HH-1003", "Rohan Household", "9777777777", "8 Park Street", "Ward 2"),
        ]
        for h in initial_households:
            q("INSERT INTO households(id,owner,phone,address,ward) VALUES(?,?,?,?,?)", h)
        q("INSERT INTO members VALUES(?,?,?,?)", ("M-1", "HH-1001", "Household Member", "9999999999"))
        q("INSERT INTO collectors VALUES(?,?,?)", ("CL-001", "Ramesh Kumar", "Ward 1"))
        q("INSERT INTO collectors VALUES(?,?,?)", ("CL-002", "Lakshmi Devi", "Ward 2"))
        for r in REWARDS:
            q("INSERT INTO rewards VALUES(?,?,?,?,?)", (str(uuid.uuid4()), r[0], r[1], r[2], 1))
    seed_demo_activity()



def seed_demo_activity():
    """Create believable, initial activity records for the application.
    Runs only when there are no collection records, so real user activity is not overwritten.
    """
    if q("SELECT id FROM collections LIMIT 1", fetch=True):
        return
    today = date.today()
    initial_activity = [
        ("HH-1001", "CL-001", 0, 1, "Properly Segregated", "Household collected and waste separated correctly."),
        ("HH-1002", "CL-001", 1, 1, "Properly Segregated", "Food and dry waste separated."),
        ("HH-1003", "CL-002", 2, 1, "Partially Segregated", "Resident reminded to separate wet and dry waste."),
        ("HH-1001", "CL-001", 7, 1, "Properly Segregated", "Weekly verification."),
        ("HH-1002", "CL-001", 8, 1, "Properly Segregated", "Weekly verification."),
        ("HH-1001", "CL-001", 14, 1, "Properly Segregated", "Weekly verification."),
        ("HH-1003", "CL-002", 15, 0, "Improperly Segregated", "Collection missed; follow-up required."),
    ]
    for hid, cid, days_ago, collected, seg, note in initial_activity:
        d = today.fromordinal(today.toordinal() - days_ago).isoformat()
        now = datetime.now().isoformat(timespec="seconds")
        coll_id = str(uuid.uuid4())
        q("INSERT INTO collections VALUES(?,?,?,?,?,?,?,?)",
          (coll_id, hid, cid, d, collected, seg, note, now))
        if collected and seg == "Properly Segregated":
            # Prevent accidental double-awarding if this seed is ever retried.
            q("INSERT INTO points_transactions VALUES(?,?,?,?,?,?,?)",
              (str(uuid.uuid4()), hid, "Weekly segregation", 25, coll_id, now, "Collector verification"))

    now = datetime.now().isoformat(timespec="seconds")
    q("INSERT INTO complaints VALUES(?,?,?,?,?,?,?,?)", (
        str(uuid.uuid4()), "HH-1003", "Waste not collected",
        "Collection vehicle did not arrive during the expected morning window.",
        "8 Park Street", "", "Pending", now))
    q("INSERT INTO complaints VALUES(?,?,?,?,?,?,?,?)", (
        str(uuid.uuid4()), "HH-1002", "Collection point is overflowing",
        "Community collection point needs an additional pickup.",
        "24 Lake Road", "", "In Progress", now))
    q("INSERT INTO dumping_reports VALUES(?,?,?,?,?,?,?)", (
        str(uuid.uuid4()), "HH-1001", "Market Road, Ward 1",
        "Mixed household waste has been dumped beside an empty plot.",
        "", "Verified", now))
    q("INSERT INTO dumping_reports VALUES(?,?,?,?,?,?,?)", (
        str(uuid.uuid4()), "HH-1002", "Lake Road bus stop, Ward 1",
        "Small recurring dumping spot near the bus stop.",
        "", "Team Assigned", now))


def scan_qr_image(uploaded):
    """Decode a household QR from a camera/uploaded image when OpenCV is available."""
    if uploaded is None or cv2 is None:
        return None
    try:
        data = uploaded.getvalue()
        arr = __import__('numpy').frombuffer(data, dtype=__import__('numpy').uint8)
        image = cv2.imdecode(arr, cv2.IMREAD_COLOR)
        if image is None:
            return None
        detector = cv2.QRCodeDetector()
        value, _, _ = detector.detectAndDecode(image)
        return value.strip().upper() if value else None
    except Exception:
        return None

def points(hid):
    row = q(
        "SELECT COALESCE(SUM(points),0) p FROM points_transactions WHERE household_id=?",
        (hid,), True
    )[0]
    return int(row["p"])


def month_points(hid):
    start = date.today().replace(day=1).isoformat()
    row = q(
        "SELECT COALESCE(SUM(points),0) p FROM points_transactions WHERE household_id=? AND created_at>=?",
        (hid, start), True
    )[0]
    return max(0, min(100, int(row["p"])))


def current_user_hid():
    return st.session_state.get("household_id", "HH-1001")


def qr_bytes(hid):
    b = io.BytesIO()
    qrcode.make(hid).save(b, format="PNG")
    return b.getvalue()

# -----------------------------------------------------------------------------
# UI HELPERS
# -----------------------------------------------------------------------------
def css():
    st.markdown("""
    <style>
    :root {
        --green:#087443;
        --green2:#13a765;
        --dark:#10231b;
        --ink:#17231e;
        --muted:#65736c;
        --soft:#f4f8f5;
        --line:#dfe9e3;
        --gold:#d99b17;
        --red:#c63f3f;
    }

    .stApp { background: #f5f8f6; color: var(--ink); }
    .block-container { max-width: 1220px; padding: 1.2rem 2rem 3rem; }
    [data-testid="stSidebar"] { background: #10231b; }
    [data-testid="stSidebar"] * { color: #f4faf7 !important; }
    [data-testid="stSidebar"] .stButton > button { background: transparent; border: 1px solid rgba(255,255,255,.12); color:white; }
    [data-testid="stSidebar"] .stButton > button:hover { background:#174d37; border-color:#2d8d61; }

    h1,h2,h3,h4 { color: var(--ink) !important; letter-spacing:-.02em; }
    label, .stMarkdown p, .stCaption { color: var(--ink) !important; }
    .stCaption { color: var(--muted) !important; }

    input, textarea, [data-baseweb="select"] > div {
        background:#ffffff !important; color:#18231e !important;
        border-color:#ccd9d2 !important;
    }
    input::placeholder, textarea::placeholder { color:#84918b !important; }
    [data-baseweb="select"] * { color:#18231e !important; }

    .hero {
        background: linear-gradient(120deg,#0b5f39,#0d8b52);
        border-radius: 24px; padding: 30px 32px; color:white; margin-bottom:22px;
        box-shadow: 0 12px 30px rgba(8,116,67,.13);
    }
    .hero h1,.hero h2,.hero h3,.hero p { color:white !important; margin:0; }
    .hero h1,.hero h2 { font-weight:800; }
    .hero p { opacity:.9; margin-top:7px; }

    .eyebrow { text-transform:uppercase; letter-spacing:.12em; font-size:.72rem; font-weight:800; color:#58a77e; margin-bottom:6px; }
    .section-title { font-size:1.28rem; font-weight:800; margin: 18px 0 5px; color:#17231e; }
    .section-sub { color:#65736c; margin-bottom:14px; }

    .card { background:#fff; border:1px solid var(--line); border-radius:18px; padding:20px; margin-bottom:16px; box-shadow:0 5px 18px rgba(16,35,27,.04); }
    .soft-card { background:#eef7f1; border:1px solid #d8eadf; border-radius:18px; padding:18px; margin-bottom:16px; }
    .action-card { background:#fff; border:1px solid var(--line); border-radius:18px; padding:18px; min-height:130px; }
    .action-icon { font-size:1.65rem; }
    .action-title { font-weight:800; font-size:1rem; margin-top:8px; color:#17231e; }
    .action-text { color:#65736c; font-size:.88rem; line-height:1.45; }

    .points-number { font-size:2.25rem; font-weight:900; color:#0b7042; }
    .points-label { color:#65736c; font-size:.9rem; }
    .progress-track { background:#dfece4; height:11px; border-radius:20px; overflow:hidden; margin:10px 0 5px; }
    .progress-fill { background:linear-gradient(90deg,#0a7b47,#23b56e); height:100%; border-radius:20px; }

    .status-good { display:inline-block; padding:5px 10px; border-radius:999px; background:#e5f6ec; color:#087443; font-weight:700; font-size:.8rem; }
    .status-warn { display:inline-block; padding:5px 10px; border-radius:999px; background:#fff4d9; color:#8a6100; font-weight:700; font-size:.8rem; }
    .status-bad { display:inline-block; padding:5px 10px; border-radius:999px; background:#fde8e8; color:#a83232; font-weight:700; font-size:.8rem; }

    .form-intro { background:#f0f7f3; border-left:4px solid #0b8b50; padding:14px 16px; border-radius:10px; margin-bottom:18px; }
    .form-intro strong { color:#0b5f39; }

    .empty { text-align:center; padding:32px 18px; background:#f8fbf9; border:1px dashed #cbdad2; border-radius:16px; color:#65736c; }
    .empty-icon { font-size:2rem; margin-bottom:7px; }

    .login-shell { max-width:930px; margin:3rem auto; }
    .login-brand { text-align:center; margin-bottom:25px; }
    .login-brand .logo { font-size:3rem; }
    .login-brand h1 { font-size:2.4rem; margin:5px 0; }
    .login-brand p { color:#65736c; }

    div.stButton > button[kind="primary"] { background:#0b7b47; border:0; color:white; font-weight:800; border-radius:11px; }
    div.stButton > button { border-radius:11px; min-height:44px; }


    .worker-steps { display:grid; grid-template-columns:repeat(4,1fr); gap:10px; margin:4px 0 24px; }
    .worker-steps div { background:#fff; border:1px solid var(--line); border-radius:14px; padding:12px; display:flex; align-items:center; gap:9px; color:#42534b; font-size:.88rem; }
    .worker-steps b { width:27px; height:27px; display:grid; place-items:center; border-radius:50%; background:#e7f5ed; color:#087443; }
    .worker-house { display:flex; justify-content:space-between; align-items:center; background:#fff; border:1px solid var(--line); border-radius:20px; padding:20px 24px; margin:16px 0; box-shadow:0 5px 18px rgba(16,35,27,.04); }
    .worker-house h2 { margin:0 0 4px; }
    .worker-house p { margin:0; color:#65736c; }
    .worker-house-stat { min-width:90px; text-align:center; border-left:1px solid var(--line); padding-left:24px; }
    .worker-house-stat b { display:block; font-size:1.6rem; color:#087443; }
    .worker-house-stat span { color:#65736c; font-size:.78rem; }
    .notice-good { background:#e8f7ee; border:1px solid #bde4cc; color:#145d3a; border-radius:16px; padding:17px 19px; margin:15px 0; }
    .verify-rule { background:#fff8df; border:1px solid #f0df9f; border-radius:12px; padding:12px 14px; margin:10px 0 16px; color:#69520b; font-size:.88rem; }
    .alert-card { border-radius:18px; padding:18px; min-height:142px; border:1px solid; display:flex; flex-direction:column; gap:3px; }
    .alert-card span { font-size:1.5rem; }
    .alert-card b { font-size:1.9rem; line-height:1.1; }
    .alert-card strong { font-size:.95rem; }
    .alert-card small { color:#65736c; line-height:1.35; }
    .alert-card.red { background:#fff2f2; border-color:#f0cccc; color:#8c2e2e; }
    .alert-card.amber { background:#fff8e7; border-color:#efdfad; color:#755600; }
    .alert-card.green { background:#edf8f1; border-color:#c9e7d3; color:#12623d; }
    .performance-card { background:#fff; border:1px solid var(--line); border-radius:16px; padding:16px; margin-bottom:10px; }
    .perf-row { display:flex; justify-content:space-between; font-weight:800; }
    .performance-card small { color:#65736c; }
    .map-card { background:#eaf4ee; border:1px solid #cfe1d6; border-radius:20px; padding:18px; min-height:245px; }
    .map-title { font-weight:800; margin-bottom:12px; }
    .map-grid { height:155px; border-radius:16px; background:linear-gradient(135deg,#dcebe2,#f7fbf8); display:grid; grid-template-columns:repeat(3,1fr); grid-template-rows:repeat(2,1fr); place-items:center; border:1px dashed #b8d0c1; }
    .map-dot { font-size:1.8rem; text-align:center; }
    .map-dot small { display:block; font-size:.67rem; color:#65736c; margin-top:-4px; }
    .map-dot.green { color:#13824e; }
    .map-dot.amber { color:#d49a12; }
    .map-dot.red { color:#c63f3f; }
    .map-note { color:#65736c; font-size:.72rem; margin-top:10px; }
    .mini-title { font-weight:800; margin:4px 0 15px; }
    .signal-line { background:#fff; border:1px solid var(--line); border-radius:12px; padding:12px; margin-bottom:9px; }
    .signal-dot { display:inline-block; width:9px; height:9px; border-radius:50%; margin-right:8px; }
    .signal-dot.red { background:#c63f3f; }
    .signal-dot.amber { background:#d49a12; }
    .signal-dot.green { background:#13824e; }

    /* Clickable municipal KPI cards */
    div.stButton > button[kind="secondary"] {
        background:#ffffff !important; color:#17231e !important; border:1px solid #d5e2da !important;
        border-radius:18px !important; min-height:104px !important; box-shadow:0 5px 18px rgba(16,35,27,.05);
        white-space:pre-line !important; text-align:left !important; padding:14px 16px !important;
        font-weight:800 !important;
    }
    div.stButton > button[kind="secondary"] p { color:#17231e !important; line-height:1.35 !important; }
    div.stButton > button[kind="secondary"]:hover { border-color:#0b7b47 !important; color:#0b7042 !important; }

    .role-card { background:#fff; border:1px solid #e2ebe5; border-radius:22px; padding:24px 22px 0; margin-bottom:16px; box-shadow:0 8px 24px rgba(16,35,27,.06); text-align:center; }
    .role-icon { font-size:2.6rem; line-height:1; margin-bottom:8px; }
    .role-title { font-size:1.25rem; font-weight:850; color:#17231e; }
    .role-text { color:#65736c; font-size:.9rem; margin:8px 0 20px; }
    .leader-card { background:#fff; border:1px solid var(--line); border-radius:18px; padding:16px; min-height:118px; box-shadow:0 5px 18px rgba(16,35,27,.04); }
    .leader-rank { font-size:.78rem; font-weight:900; color:#9a6a00; letter-spacing:.08em; }
    .leader-name { font-size:1.05rem; font-weight:850; margin-top:4px; }
    .leader-points { font-size:1.55rem; font-weight:900; color:#0b7042; }
    .dashboard-label { font-size:.82rem; color:#65736c; margin-bottom:4px; }
    .detail-card { background:#fff; border:1px solid var(--line); border-radius:18px; padding:18px; margin-bottom:12px; }
    .collector-kpi-note { color:#65736c; font-size:.78rem; margin-top:5px; }
    @media(max-width:800px){ .block-container{padding:1rem}.hero{padding:22px}.login-shell{margin:1rem auto}.worker-steps{grid-template-columns:1fr 1fr}.worker-house{align-items:flex-start}.worker-house-stat{padding-left:12px} }
    </style>
    """, unsafe_allow_html=True)


def hero(title, subtitle, eyebrow=None):
    e = f'<div class="eyebrow">{eyebrow}</div>' if eyebrow else ''
    st.markdown(f'<div class="hero">{e}<h2>{title}</h2><p>{subtitle}</p></div>', unsafe_allow_html=True)


def section(title, subtitle=None):
    st.markdown(f'<div class="section-title">{title}</div>', unsafe_allow_html=True)
    if subtitle:
        st.markdown(f'<div class="section-sub">{subtitle}</div>', unsafe_allow_html=True)


def empty_state(icon, title, text):
    st.markdown(f'<div class="empty"><div class="empty-icon">{icon}</div><strong>{title}</strong><br><span>{text}</span></div>', unsafe_allow_html=True)


def status_badge(text):
    low = str(text).lower()
    cls = "status-good" if any(x in low for x in ["proper", "collected", "resolved", "cleaned", "available", "completed"]) else "status-bad" if any(x in low for x in ["improper", "not collected", "pending"]) else "status-warn"
    return f'<span class="{cls}">{text}</span>'

# -----------------------------------------------------------------------------
# LOGIN
# -----------------------------------------------------------------------------
def login():
    st.markdown('<div class="login-shell">', unsafe_allow_html=True)
    st.markdown('<div class="login-brand"><div class="logo">♻️</div><h1>Waste2Wallet</h1><p>Clean homes. Smarter collection. Greener communities.</p></div>', unsafe_allow_html=True)

    roles = [
        ("👫", "Citizen", "Report hotspots, earn Green Points, track rewards & utility discounts.", "citizen"),
        ("🧹", "Sanitation Worker", "Scan household QR codes, log collections, verify segregation.", "collector"),
        ("🏛️", "Government Officer", "Monitor city-wide analytics, verify reports, manage wards.", "municipality"),
    ]
    for icon, title, text, key in roles:
        st.markdown(f'<div class="role-card"><div class="role-icon">{icon}</div><div class="role-title">{title}</div><div class="role-text">{text}</div></div>', unsafe_allow_html=True)
        if key == "citizen":
            if st.button("Login as Citizen", type="primary", use_container_width=True, key="login_citizen"):
                row = q("SELECT * FROM households WHERE phone=?", ("9999999999",), True)
                if row:
                    st.session_state.logged = True
                    st.session_state.role = "Citizen"
                    st.session_state.household_id = row[0]["id"]
                    st.session_state.page = "Home"
                    st.rerun()
        elif key == "collector":
            if st.button("Login as Sanitation Worker", type="primary", use_container_width=True, key="login_collector"):
                st.session_state.logged = True
                st.session_state.role = "Collector"
                st.session_state.collector_id = "CL-001"
                st.session_state.page = "Collector"
                st.rerun()
        else:
            if st.button("Login as Government Officer", type="primary", use_container_width=True, key="login_admin"):
                st.session_state.logged = True
                st.session_state.role = "Admin"
                st.session_state.page = "Admin"
                st.rerun()
    st.markdown('</div>', unsafe_allow_html=True)

# -----------------------------------------------------------------------------
# CITIZEN HOME
# -----------------------------------------------------------------------------
def citizen():
    hid = current_user_hid()
    h = q("SELECT * FROM households WHERE id=?", (hid,), True)[0]
    p = points(hid)
    mp = month_points(hid)
    progress = int((mp / 100) * 100)

    hero(f'Good evening, {h["owner"].split()[0]} 👋', "Your household's waste journey, collection status and rewards in one place.", "HOUSEHOLD DASHBOARD")

    c1, c2, c3 = st.columns([1.25, 1, 1])
    with c1:
        st.markdown(f'''<div class="card"><div class="eyebrow">GREEN POINTS</div><div class="points-number">{p}</div><div class="points-label">Total household points</div></div>''', unsafe_allow_html=True)
    with c2:
        st.markdown(f'''<div class="card"><div class="eyebrow">THIS MONTH</div><div class="points-number">{mp}<span style="font-size:1rem;color:#65736c"> / 100</span></div><div class="points-label">{progress}% monthly goal reached</div></div>''', unsafe_allow_html=True)
    with c3:
        st.markdown(f'''<div class="card"><div class="eyebrow">HOUSEHOLD</div><div style="font-size:1.25rem;font-weight:850;color:#17231e">{hid}</div><div class="points-label">{h["ward"]} · {h["address"]}</div></div>''', unsafe_allow_html=True)

    st.markdown(f'''<div class="card"><div style="display:flex;justify-content:space-between;align-items:end"><div><strong>🌱 Your monthly segregation goal</strong><br><span style="color:#65736c">Earn 25 points for each successfully verified week.</span></div><strong>{mp}/100</strong></div><div class="progress-track"><div class="progress-fill" style="width:{progress}%"></div></div><span style="color:#65736c;font-size:.85rem">{mp//25} of 4 weekly rewards completed</span></div>''', unsafe_allow_html=True)

    section("♻️ This week's collection", "The next 25 points are earned when your collector verifies both collection and proper segregation.")
    recent = q("SELECT * FROM collections WHERE household_id=? ORDER BY created_at DESC LIMIT 1", (hid,), True)
    if recent:
        r = recent[0]
        collected = "Collected" if r["collected"] else "Not collected"
        badge = status_badge(collected)
        seg = status_badge(r["segregation"])
        st.markdown(f'''<div class="soft-card"><div style="display:flex;justify-content:space-between;gap:15px;align-items:center"><div><strong>Latest verification · {r["collection_date"]}</strong><br><span style="color:#65736c">Collection {badge} &nbsp; Segregation {seg}</span></div><div style="text-align:right"><strong>{"+25 points" if r["collected"] and r["segregation"]=="Properly Segregated" else "+0 points"}</strong><br><span style="font-size:.8rem;color:#65736c">verified by collector</span></div></div></div>''', unsafe_allow_html=True)
    else:
        st.markdown('<div class="soft-card"><strong>🚛 Your first collection is waiting.</strong><br><span style="color:#65736c">Your points will appear here after the collector verifies your household.</span></div>', unsafe_allow_html=True)

    section("✨ Quick actions", "Everything you may need is one click away.")
    actions = [
        ("📍", "Report dumping", "Seen an illegal dumping spot? Help your ward clean it up.", "Community"),
        ("🚛", "Missed collection", "Tell the municipality if your household was skipped.", "Complaints"),
        ("🔄", "Reuse an item", "Give clothes, books and other reusable items a second life.", "Recycle"),
        ("🎁", "View rewards", "Redeem your household reward once each month.", "Rewards"),
    ]
    cols = st.columns(4)
    for col, (icon, title, text, key) in zip(cols, actions):
        with col:
            st.markdown(f'<div class="action-card"><div class="action-icon">{icon}</div><div class="action-title">{title}</div><div class="action-text">{text}</div></div>', unsafe_allow_html=True)
            if st.button("Open →", key="home_"+key, use_container_width=True):
                st.session_state.page = key
                st.rerun()

    section("🏆 Your ward", "A small nudge to keep the whole neighbourhood moving in the right direction.")
    rank_rows = q("""SELECT h.id,COALESCE(SUM(pt.points),0) total FROM households h
                     LEFT JOIN points_transactions pt ON pt.household_id=h.id
                     WHERE h.ward=? GROUP BY h.id ORDER BY total DESC""", (h["ward"],), True)
    rank = next((i + 1 for i, r in enumerate(rank_rows) if r["id"] == hid), len(rank_rows) + 1)
    st.markdown(f'<div class="card"><strong>🏆 Household rank: #{rank}</strong><br><span style="color:#65736c">in {h["ward"]} · Keep segregating every week to move up.</span></div>', unsafe_allow_html=True)

# -----------------------------------------------------------------------------
# HOUSEHOLD
# -----------------------------------------------------------------------------
def household_page():
    hid = current_user_hid()
    h = q("SELECT * FROM households WHERE id=?", (hid,), True)[0]
    hero("🏠 Your household", "Manage your household identity, family members and collection QR.", "HOUSEHOLD PROFILE")

    a, b = st.columns([1.35, .65])
    with a:
        st.markdown(f'''<div class="card"><div class="eyebrow">HOUSEHOLD DETAILS</div><h3 style="margin-top:0">{hid}</h3><p><strong>Area:</strong> {h["ward"]}<br><strong>Address:</strong> {h["address"]}<br><strong>Registered mobile:</strong> {h["phone"]}</p></div>''', unsafe_allow_html=True)
    with b:
        st.markdown('<div class="card" style="text-align:center"><div class="eyebrow">COLLECTION QR</div>', unsafe_allow_html=True)
        st.image(qr_bytes(hid), width=150)
        st.caption("Show this QR to the waste collector.")
        st.download_button("Download household QR", qr_bytes(hid), "household_qr.png", "image/png", use_container_width=True)
        st.markdown('</div>', unsafe_allow_html=True)

    section("👨‍👩‍👧 Family members", "Everyone in the house contributes to the same household Green Point balance.")
    rows = q("SELECT name,phone FROM members WHERE household_id=?", (hid,), True)
    if rows:
        st.dataframe(pd.DataFrame([dict(x) for x in rows]), hide_index=True, use_container_width=True)
    else:
        empty_state("👨‍👩‍👧", "No family members added yet", "Add the people in your household below.")

    with st.form("add_member"):
        c1, c2 = st.columns(2)
        name = c1.text_input("Member name", placeholder="e.g. Ananya")
        phone = c2.text_input("Member mobile", placeholder="Optional")
        ok = st.form_submit_button("+ Add family member", type="primary")
        if ok:
            if not name.strip():
                st.error("Please enter the member's name.")
            else:
                q("INSERT INTO members VALUES(?,?,?,?)", (str(uuid.uuid4()), hid, name.strip(), phone.strip()))
                st.success("Family member added to the household.")
                st.rerun()

# -----------------------------------------------------------------------------
# COLLECTION HISTORY
# -----------------------------------------------------------------------------
def waste_page():
    hid = current_user_hid()
    hero("♻️ Waste collection", "See exactly when your household was collected and whether the waste was properly segregated.", "COLLECTION HISTORY")
    section("Your verification history", "25 points are awarded only after a collector confirms proper segregation.")
    rows = q("""SELECT collection_date Date,
              CASE collected WHEN 1 THEN 'Collected' ELSE 'Not collected' END 'Collection',
              segregation 'Segregation', notes Notes
              FROM collections WHERE household_id=? ORDER BY created_at DESC""", (hid,), True)
    if rows:
        df = pd.DataFrame([dict(x) for x in rows])
        st.dataframe(df, hide_index=True, use_container_width=True)
    else:
        empty_state("🚛", "No collection records yet", "Your collector will create the first record after your next visit.")

# -----------------------------------------------------------------------------
# COMMUNITY
# -----------------------------------------------------------------------------
def community():
    hero("📍 Cleaner streets start with us", "See existing dumping reports in your community and add a new one only when the location has not already been reported.", "COMMUNITY CLEANLINESS")

    section("Reported dumping locations", "Statuses help residents and municipal teams see what still needs attention.")
    rows = q("SELECT id ID,location Location,status Status,description Description,created_at Reported FROM dumping_reports ORDER BY created_at DESC", fetch=True)
    if rows:
        st.dataframe(pd.DataFrame([dict(x) for x in rows]), hide_index=True, use_container_width=True)
    else:
        empty_state("🧹", "No dumping spots reported yet", "Your community is ready for its first cleanliness report.")

    section("📸 Have you spotted a dumping problem?", "Report the location so the municipal team can investigate and clean it.")
    st.markdown('''<div class="form-intro"><strong>What makes a useful report?</strong><br>Give us a recognisable location, briefly explain what you saw, and add a photo if you can. You receive a small incentive for a valid community report.</div>''', unsafe_allow_html=True)
    with st.form("dump"):
        loc = st.text_input("📍 Where did you notice it?", placeholder="Street, landmark, bus stop or area")
        desc = st.text_area("📝 What did you see?", placeholder="Example: Mixed household waste has been dumped beside the empty plot for several days.")
        photo = st.file_uploader("📷 Add a photo (optional)", type=["png", "jpg", "jpeg"])
        submit = st.form_submit_button("Submit community report +5 points", type="primary")
        if submit:
            if not loc.strip() or not desc.strip():
                st.error("Please provide both the location and a short description.")
            else:
                existing = q("SELECT id FROM dumping_reports WHERE lower(location)=lower(?) AND status!='Cleaned'", (loc.strip(),), True)
                if existing:
                    st.warning("This location already has an open report. You do not need to submit it again.")
                else:
                    rid = str(uuid.uuid4())
                    now = datetime.now().isoformat(timespec="seconds")
                    q("INSERT INTO dumping_reports VALUES(?,?,?,?,?,?,?)", (rid, current_user_hid(), loc.strip(), desc.strip(), photo.name if photo else "", "Reported", now))
                    # Small incentive; keep this separate from the weekly segregation reward.
                    q("INSERT INTO points_transactions VALUES(?,?,?,?,?,?,?)", (str(uuid.uuid4()), current_user_hid(), "Valid community report", 5, None, now, "Illegal dumping report"))
                    st.success("Report submitted. Thank you for helping your community. +5 Green Points")
                    st.rerun()

# -----------------------------------------------------------------------------
# REUSE & RECYCLE
# -----------------------------------------------------------------------------
def recycle():
    hid = current_user_hid()
    hero("🔄 Give it a second life", "Before throwing something away, see if another person can reuse it or send it for recycling.", "REUSE & RECYCLE")
    section("List something you no longer need", "Clothes, books, electronics and other reusable items can stay in circulation instead of becoming waste.")
    with st.form("item"):
        c1, c2 = st.columns(2)
        cat = c1.selectbox("♻️ What is it?", ["Clothes", "Books", "Electronics", "Furniture", "Toys", "Other"])
        cond = c2.selectbox("✨ Condition", ["Good", "Usable", "Damaged"])
        desc = st.text_area("📝 Describe the item", placeholder="Example: Two gently used college textbooks.")
        loc = st.text_input("📍 Area", placeholder="Neighbourhood or locality")
        photo = st.file_uploader("📷 Photo (optional)", type=["png", "jpg", "jpeg"])
        submit = st.form_submit_button("List this item", type="primary")
        if submit:
            if not desc.strip() or not loc.strip():
                st.error("Please add a description and area.")
            else:
                q("INSERT INTO recyclable_items VALUES(?,?,?,?,?,?,?,?)", (str(uuid.uuid4()), hid, cat, cond, desc.strip(), loc.strip(), "Available", datetime.now().isoformat(timespec="seconds")))
                st.success("Your item is now visible in the reuse community.")
                st.rerun()

    section("🌱 Available nearby", "Browse items other households have offered for reuse or recycling.")
    rows = q("""SELECT category Category,condition Condition,description Description,location Location,status Status
              FROM recyclable_items WHERE status='Available' ORDER BY created_at DESC""", fetch=True)
    if rows:
        st.dataframe(pd.DataFrame([dict(x) for x in rows]), hide_index=True, use_container_width=True)
    else:
        empty_state("🔄", "Nothing listed yet", "Be the first household to give an item a second life.")

# -----------------------------------------------------------------------------
# REWARDS
# -----------------------------------------------------------------------------
def rewards():
    hid = current_user_hid()
    hero("🎁 Monthly rewards", "Your household can redeem one reward each month after building Green Points through verified waste segregation.", "GREEN REWARDS")
    p = points(hid)
    start = date.today().replace(day=1).isoformat()
    used = q("SELECT id FROM redemptions WHERE household_id=? AND redemption_date>=?", (hid, start), True)
    st.markdown(f'''<div class="card"><div class="eyebrow">AVAILABLE BALANCE</div><div class="points-number">{p}</div><div class="points-label">Green Points</div></div>''', unsafe_allow_html=True)
    if used:
        st.markdown('<div class="soft-card"><strong>✓ Monthly redemption already used</strong><br><span style="color:#65736c">Your household can redeem another reward when the next month begins.</span></div>', unsafe_allow_html=True)
    else:
        st.markdown('<div class="form-intro"><strong>One household. One reward each month.</strong><br>This keeps the incentive sustainable while rewarding consistent segregation.</div>', unsafe_allow_html=True)

    rows = q("SELECT * FROM rewards WHERE active=1", fetch=True)
    for r in rows:
        c1, c2, c3 = st.columns([1.4, 2, .75])
        with c1:
            st.markdown(f"**🎁 {r['name']}**")
        with c2:
            st.write(r["description"])
            st.caption(f"Requires {r['points_required']} points")
        with c3:
            if st.button("Redeem", key="redeem_" + r["id"], disabled=bool(used or p < r["points_required"]), use_container_width=True):
                now = datetime.now().isoformat(timespec="seconds")
                q("INSERT INTO points_transactions VALUES(?,?,?,?,?,?,?)", (str(uuid.uuid4()), hid, "Reward redemption", -r["points_required"], None, now, "Monthly reward"))
                q("INSERT INTO redemptions VALUES(?,?,?,?,?,?)", (str(uuid.uuid4()), hid, r["id"], r["points_required"], date.today().isoformat(), "Completed"))
                st.success("Reward redeemed successfully!")
                st.rerun()

# -----------------------------------------------------------------------------
# COMPLAINTS
# -----------------------------------------------------------------------------
def complaints():
    hid = current_user_hid()
    h = q("SELECT * FROM households WHERE id=?", (hid,), True)[0]
    hero("🛠️ Something went wrong?", "Tell the municipal team what happened and where. Your household details are already linked to the complaint.", "HELP & COMPLAINTS")

    section("Report a collection problem", "Use this when the collection vehicle did not arrive or another sanitation issue affected your household.")
    with st.form("complaint"):
        cat = st.selectbox("🚨 What happened?", [
            "Waste not collected",
            "Waste collected but not properly handled",
            "Collection point is overflowing",
            "Other sanitation issue",
        ])
        desc = st.text_area("📝 Tell us what happened", placeholder="Example: The collection vehicle did not arrive on Tuesday morning.")
        loc = st.text_input("📍 Where did this happen?", value=h["address"], placeholder="Street or landmark")
        photo = st.file_uploader("📷 Add a photo (optional)", type=["png", "jpg", "jpeg"])
        submit = st.form_submit_button("Raise complaint", type="primary")
        if submit:
            if not desc.strip() or not loc.strip():
                st.error("Please describe the issue and confirm the location.")
            else:
                q("INSERT INTO complaints VALUES(?,?,?,?,?,?,?,?)", (str(uuid.uuid4()), hid, cat, desc.strip(), loc.strip(), photo.name if photo else "", "Pending", datetime.now().isoformat(timespec="seconds")))
                st.success("Complaint raised. The municipal team can now see it in the control room.")
                st.rerun()

    section("Your complaint history", "Track what has happened to reports raised by your household.")
    rows = q("SELECT category Category,description Description,location Location,status Status,created_at Date FROM complaints WHERE household_id=? ORDER BY created_at DESC", (hid,), True)
    if rows:
        st.dataframe(pd.DataFrame([dict(x) for x in rows]), hide_index=True, use_container_width=True)
    else:
        empty_state("✅", "No complaints yet", "If a collection is missed, you can report it here.")

# -----------------------------------------------------------------------------
# COLLECTOR
# -----------------------------------------------------------------------------
def collector():
    cid = st.session_state.collector_id
    cr = q("SELECT * FROM collectors WHERE id=?", (cid,), True)[0]
    today = date.today().isoformat()

    total_today = q("SELECT COUNT(*) n FROM collections WHERE collector_id=? AND collection_date=?", (cid, today), True)[0]["n"]
    collected_today = q("SELECT COUNT(*) n FROM collections WHERE collector_id=? AND collection_date=? AND collected=1", (cid, today), True)[0]["n"]
    separated_today = q("SELECT COUNT(*) n FROM collections WHERE collector_id=? AND collection_date=? AND collected=1 AND segregation='Properly Segregated'", (cid, today), True)[0]["n"]
    ward_homes = q("SELECT COUNT(*) n FROM households WHERE ward=?", (cr["ward"],), True)[0]["n"]
    pending_homes = max(0, ward_homes - total_today)

    hero("🧹 Worker dashboard", f"{cr['name']} · {cr['ward']} · Complete today's collection route quickly and accurately.", "FIELD OPERATIONS")

    if "collector_focus" not in st.session_state:
        st.session_state.collector_focus = None
    k1,k2,k3,k4 = st.columns(4)
    cards = [
        ("📋", "Verified today", total_today, "verified"),
        ("🚛", "Collected", collected_today, "collected"),
        ("♻️", "Properly separated", separated_today, "segregated"),
        ("⏳", "Households remaining", pending_homes, "remaining"),
    ]
    for col, (icon, label, value, key) in zip([k1,k2,k3,k4], cards):
        with col:
            if st.button(f"{icon}\n{label}\n{value}", use_container_width=True, key="collector_kpi_"+key):
                st.session_state.collector_focus = key
                st.rerun()

    focus = st.session_state.get("collector_focus")
    if focus:
        titles = {
            "verified": ("📋 Today's verifications", "Every household record completed by this worker today."),
            "collected": ("🚛 Collections completed", "Households where the collector confirmed that waste was collected."),
            "segregated": ("♻️ Proper segregation", "Households that passed today's segregation check."),
            "remaining": ("⏳ Households remaining", f"Registered households in {cr['ward']} that do not yet have a verification today."),
        }
        ft, fs = titles[focus]
        section(ft, fs)
        if st.button("✕ Close dashboard details", key="close_collector_focus"):
            st.session_state.collector_focus = None
            st.rerun()
        if focus in {"verified","collected","segregated"}:
            condition = ""
            if focus == "collected": condition = " AND collected=1"
            if focus == "segregated": condition = " AND collected=1 AND segregation='Properly Segregated'"
            rows = q(f"SELECT collection_date Date, household_id Household, segregation Segregation, CASE collected WHEN 1 THEN 'Collected' ELSE 'Not collected' END Collection, notes Notes FROM collections WHERE collector_id=? AND collection_date=?{condition} ORDER BY created_at DESC", (cid, today), True)
            if rows:
                st.dataframe(pd.DataFrame([dict(x) for x in rows]), hide_index=True, use_container_width=True)
            else:
                empty_state("📋", "No records yet", "Completed field verifications will appear here.")
        else:
            rows = q("SELECT id Household, owner Owner, address Address, phone Phone FROM households WHERE ward=? AND id NOT IN (SELECT household_id FROM collections WHERE collector_id=? AND collection_date=?) ORDER BY owner", (cr["ward"], cid, today), True)
            if rows:
                st.dataframe(pd.DataFrame([dict(x) for x in rows]), hide_index=True, use_container_width=True)
            else:
                empty_state("🎉", "Route complete", "All households in your current ward have a verification today.")

    section("🗺️ Today's route", f"{total_today} of {ward_homes} households in {cr['ward']} verified today.")
    route_rows = q("SELECT h.id Household, h.owner Owner, h.address Address, CASE WHEN c.id IS NULL THEN 'Pending' WHEN c.collected=1 THEN 'Collected' ELSE 'Not collected' END Status, COALESCE(c.segregation,'—') Segregation FROM households h LEFT JOIN collections c ON h.id=c.household_id AND c.collector_id=? AND c.collection_date=? WHERE h.ward=? ORDER BY CASE WHEN c.id IS NULL THEN 0 ELSE 1 END, h.owner", (cid, today, cr["ward"]), True)
    if route_rows:
        st.dataframe(pd.DataFrame([dict(x) for x in route_rows]), hide_index=True, use_container_width=True)
    else:
        empty_state("🗺️", "No route data", "Households assigned to this ward will appear here.")

    section("📱 Verify next household", "This is the action area: scan the household QR, confirm collection and segregation, then submit the official record.")
    st.markdown('<div class="worker-steps"><div><b>1</b><span>Scan / enter QR</span></div><div><b>2</b><span>Confirm collection</span></div><div><b>3</b><span>Check segregation</span></div><div><b>4</b><span>Submit verification</span></div></div>', unsafe_allow_html=True)
    scan_a, scan_b = st.columns([1,1])
    with scan_a:
        camera = st.camera_input("📷 Scan household QR", key="collector_camera")
        decoded = scan_qr_image(camera)
        if decoded:
            st.success(f"QR detected: {decoded}")
            if q("SELECT id FROM households WHERE id=?", (decoded,), True):
                st.session_state.scan_hid = decoded
                st.rerun()
            else:
                st.error("QR detected, but this household is not registered.")
        elif camera is not None and cv2 is None:
            st.info("Camera is available, but QR decoding needs OpenCV. Use the household ID instead.")
    with scan_b:
        hid = st.text_input("Household QR / ID", placeholder="Example: HH-1001", key="collector_hid_input").strip().upper()
        if st.button("Find household →", type="primary", use_container_width=True):
            h = q("SELECT * FROM households WHERE id=?", (hid,), True)
            if h:
                st.session_state.scan_hid = hid
                st.rerun()
            else:
                st.error("Household ID not found.")
        st.caption("Manual entry is the fallback when camera scanning is unavailable.")

    scan_hid = st.session_state.get("scan_hid")
    if not scan_hid:
        empty_state("📷", "Ready for the next household", "Scan a QR code or enter a household ID to begin verification.")
        return
    h = q("SELECT * FROM households WHERE id=?", (scan_hid,), True)[0]
    members = q("SELECT COUNT(*) n FROM members WHERE household_id=?", (scan_hid,), True)[0]["n"]
    st.markdown(f'<div class="worker-house"><div><div class="eyebrow">HOUSEHOLD FOUND</div><h2>{h["id"]}</h2><p>📍 {h["address"]} · {h["ward"]}</p></div><div class="worker-house-stat"><b>{members}</b><span>members</span></div></div>', unsafe_allow_html=True)

    duplicate = q("SELECT id, collection_date, segregation FROM collections WHERE household_id=? AND strftime('%Y-%W',collection_date)=strftime('%Y-%W','now') LIMIT 1", (scan_hid,), True)
    if duplicate:
        st.markdown(f'<div class="notice-good"><b>✓ Already verified this week</b><br>This household was verified on {duplicate[0]["collection_date"]}. No second weekly reward can be created.</div>', unsafe_allow_html=True)
        if st.button("Verify another household", use_container_width=True):
            st.session_state.pop("scan_hid", None)
            st.rerun()
        return

    with st.form("verify_collection"):
        collected = st.radio("🚛 Was the household waste collected?", ["Yes — collected", "No — not collected"], horizontal=True)
        segregation = st.radio("♻️ How well was the waste separated?", ["Properly separated", "Partially separated", "Not separated"], horizontal=True)
        notes = st.text_area("📝 Optional field note", placeholder="Example: Resident was reminded to keep food waste separate.", height=90)
        evidence = st.file_uploader("📷 Optional waste photo", type=["png","jpg","jpeg"], key="collector_evidence")
        if evidence:
            st.image(evidence, caption="Evidence captured for this verification", width=260)
        st.markdown('<div class="verify-rule">💡 <b>25 points:</b> collected + properly separated. Other outcomes are recorded but do not award the weekly points.</div>', unsafe_allow_html=True)
        submit = st.form_submit_button("✓ Confirm collection", type="primary", use_container_width=True)
        if submit:
            coll_id = str(uuid.uuid4())
            now = datetime.now().isoformat(timespec="seconds")
            collected_bool = 1 if collected.startswith("Yes") else 0
            q("INSERT INTO collections VALUES(?,?,?,?,?,?,?,?)", (coll_id, scan_hid, cid, today, collected_bool, {"Properly separated":"Properly Segregated", "Partially separated":"Partially Segregated", "Not separated":"Not Segregated"}[segregation], notes.strip(), now))
            if collected_bool and segregation == "Properly separated":
                q("INSERT INTO points_transactions VALUES(?,?,?,?,?,?,?)", (str(uuid.uuid4()), scan_hid, "Weekly segregation", 25, coll_id, now, "Verified by sanitation worker"))
            st.success("Collection verification saved.")
            st.session_state.pop("scan_hid", None)
            st.rerun()

# -----------------------------------------------------------------------------
# MUNICIPALITY
# -----------------------------------------------------------------------------
def admin():
    hero("🏛️ Municipal dashboard", "See who is earning points, how collection is performing, and what needs action across the wards.", "MUNICIPAL OPERATIONS")

    top_rows = q("SELECT h.id, h.owner, h.ward, COALESCE(SUM(pt.points),0) points FROM households h LEFT JOIN points_transactions pt ON pt.household_id=h.id GROUP BY h.id ORDER BY points DESC, h.owner LIMIT 3", fetch=True)
    section("🏆 Top 3 Green households", "Recognise the households with the strongest verified contribution. Click a household to inspect its members, points and collection history.")
    lead_cols = st.columns(3)
    for idx, col in enumerate(lead_cols):
        if idx < len(top_rows):
            r = top_rows[idx]
            with col:
                st.markdown(f'<div class="leader-card"><div class="leader-rank">#{idx+1} GREEN HOUSEHOLD</div><div class="leader-name">{r["owner"]}</div><div style="color:#65736c;font-size:.8rem">{r["id"]} · {r["ward"]}</div><div class="leader-points">{int(r["points"])} <span style="font-size:.75rem;color:#65736c;font-weight:700">points</span></div></div>', unsafe_allow_html=True)
                if st.button(f"View {r['id']} →", key=f"leader_{r['id']}", use_container_width=True):
                    st.session_state.admin_household = r["id"]
                    st.rerun()
        else:
            with col: empty_state("🏠", "No household data", "Registered households will appear here.")

    selected_hid = st.session_state.get("admin_household")
    if selected_hid:
        hrow = q("SELECT * FROM households WHERE id=?", (selected_hid,), True)
        if hrow:
            h = hrow[0]
            total_p = points(selected_hid)
            month_p = month_points(selected_hid)
            members = q("SELECT name Name, phone Phone FROM members WHERE household_id=? ORDER BY name", (selected_hid,), True)
            st.markdown(f'<div class="detail-card"><div class="eyebrow">HOUSEHOLD PROFILE</div><h3>{h["owner"]} · {h["id"]}</h3><div style="color:#65736c">📍 {h["address"]} · {h["ward"]} · 📱 {h["phone"]}</div><div style="margin-top:12px"><b>{total_p} total points</b> · <b>{month_p}/100 this month</b></div></div>', unsafe_allow_html=True)
            d1,d2 = st.columns(2)
            with d1:
                st.markdown("**👨‍👩‍👧 Family members**")
                if members: st.dataframe(pd.DataFrame([dict(x) for x in members]), hide_index=True, use_container_width=True)
                else: st.caption("No additional members registered.")
            with d2:
                pts_rows = q("SELECT activity Activity, points Points, created_at Date, description Description FROM points_transactions WHERE household_id=? ORDER BY created_at DESC", (selected_hid,), True)
                st.markdown("**🪙 Points history**")
                if pts_rows: st.dataframe(pd.DataFrame([dict(x) for x in pts_rows]), hide_index=True, use_container_width=True)
                else: st.caption("No points transactions yet.")
            coll_rows = q("SELECT collection_date Date, collector_id Collector, CASE collected WHEN 1 THEN 'Collected' ELSE 'Not collected' END Collection, segregation Segregation, notes Notes FROM collections WHERE household_id=? ORDER BY created_at DESC LIMIT 10", (selected_hid,), True)
            st.markdown("**🚛 Recent collection verifications**")
            if coll_rows: st.dataframe(pd.DataFrame([dict(x) for x in coll_rows]), hide_index=True, use_container_width=True)
            else: st.caption("No collection records yet.")
            if st.button("✕ Close household details", key="close_admin_household"):
                st.session_state.admin_household = None
                st.rerun()

    households = q("SELECT COUNT(*) n FROM households", fetch=True)[0]["n"]
    today = date.today().isoformat()
    collections_today = q("SELECT COUNT(*) n FROM collections WHERE date(collection_date)=date(?)", (today,), True)[0]["n"]
    collected_today = q("SELECT COUNT(*) n FROM collections WHERE date(collection_date)=date(?) AND collected=1", (today,), True)[0]["n"]
    proper_today = q("SELECT COUNT(*) n FROM collections WHERE date(collection_date)=date(?) AND collected=1 AND segregation='Properly Segregated'", (today,), True)[0]["n"]
    pending = q("SELECT COUNT(*) n FROM complaints WHERE status!='Resolved'", fetch=True)[0]["n"]
    dumps = q("SELECT COUNT(*) n FROM dumping_reports WHERE status!='Cleaned'", fetch=True)[0]["n"]
    segregation_rate = round((proper_today / collected_today) * 100) if collected_today else 0
    collection_rate = round((collected_today / collections_today) * 100) if collections_today else 0

    section("📊 Municipal snapshot", "These four live indicators are the operational dashboard. Click any one to see the records behind the number.")
    if "admin_focus" not in st.session_state: st.session_state.admin_focus = None
    k1,k2,k3,k4 = st.columns(4)
    for col, icon, label, value, key in [
        (k1,"🏠","Registered homes",households,"homes"),
        (k2,"🚛","Collections today",collections_today,"collections"),
        (k3,"♻️","Proper segregation",f"{segregation_rate}%","segregation"),
        (k4,"🚨","Needs attention",pending+dumps,"attention")]:
        with col:
            if st.button(f"{icon}\n{label}\n{value}", use_container_width=True, key="admin_kpi_"+key):
                st.session_state.admin_focus = key
                st.rerun()

    focus = st.session_state.get("admin_focus")
    if focus:
        titles = {
            "homes": ("🏠 Registered households", "Every registered home with its owner, ward and current Green Point balance."),
            "collections": ("🚛 Today's collection records", "The households and workers behind today's collection count."),
            "segregation": ("♻️ Today's segregation checks", "See who passed, who needs improvement, and which collector verified the result."),
            "attention": ("🚨 Items needing attention", "Open complaints and active dumping reports requiring municipal action."),
        }
        ft,fs=titles[focus]
        section(ft,fs)
        if st.button("✕ Close snapshot details", key="close_admin_focus"):
            st.session_state.admin_focus=None
            st.rerun()
        if focus=="homes":
            rows=q("SELECT h.id Household,h.owner Owner,h.ward Ward,h.phone Phone,COALESCE(SUM(pt.points),0) TotalPoints,COALESCE(SUM(CASE WHEN pt.created_at>=? THEN pt.points ELSE 0 END),0) MonthPoints FROM households h LEFT JOIN points_transactions pt ON pt.household_id=h.id GROUP BY h.id ORDER BY TotalPoints DESC", (date.today().replace(day=1).isoformat(),), True)
            if rows: st.dataframe(pd.DataFrame([dict(x) for x in rows]), hide_index=True, use_container_width=True)
        elif focus=="collections":
            rows=q("SELECT c.collection_date Date,c.household_id Household,c.collector_id Collector,CASE c.collected WHEN 1 THEN 'Collected' ELSE 'Not collected' END Collection,c.segregation Segregation FROM collections c WHERE date(c.collection_date)=date(?) ORDER BY c.created_at DESC", (today,), True)
            if rows: st.dataframe(pd.DataFrame([dict(x) for x in rows]), hide_index=True, use_container_width=True)
            else: empty_state("🚛","No collections recorded today","Collector verifications will appear here.")
        elif focus=="segregation":
            rows=q("SELECT c.household_id Household,h.owner Owner,c.collector_id Collector,c.segregation Segregation,CASE c.collected WHEN 1 THEN 'Collected' ELSE 'Not collected' END Collection FROM collections c JOIN households h ON h.id=c.household_id WHERE date(c.collection_date)=date(?) ORDER BY c.created_at DESC", (today,), True)
            if rows: st.dataframe(pd.DataFrame([dict(x) for x in rows]), hide_index=True, use_container_width=True)
            else: empty_state("♻️","No checks yet","Today's collector checks will populate this view.")
        else:
            a,b=st.columns(2)
            with a:
                rows=q("SELECT id ID,household_id Household,category Category,location Location,status Status FROM complaints WHERE status!='Resolved' ORDER BY created_at DESC", fetch=True)
                st.markdown(f"**🚛 {len(rows)} open complaints**")
                if rows: st.dataframe(pd.DataFrame([dict(x) for x in rows]), hide_index=True, use_container_width=True)
            with b:
                rows=q("SELECT id ID,reporter_household_id Household,location Location,status Status FROM dumping_reports WHERE status!='Cleaned' ORDER BY created_at DESC", fetch=True)
                st.markdown(f"**📍 {len(rows)} active dumping reports**")
                if rows: st.dataframe(pd.DataFrame([dict(x) for x in rows]), hide_index=True, use_container_width=True)

    section("🔴 Action center", "Resolve service issues before reviewing historical records.")
    ac1,ac2,ac3=st.columns(3)
    with ac1: st.markdown(f'<div class="alert-card red"><span>🚛</span><b>{pending}</b><strong>open complaints</strong><small>Missed collection and sanitation issues</small></div>', unsafe_allow_html=True)
    with ac2: st.markdown(f'<div class="alert-card amber"><span>📍</span><b>{dumps}</b><strong>dumping reports</strong><small>Locations waiting for investigation</small></div>', unsafe_allow_html=True)
    with ac3: st.markdown(f'<div class="alert-card green"><span>♻️</span><b>{segregation_rate}%</b><strong>proper segregation</strong><small>Among collected homes today</small></div>', unsafe_allow_html=True)

    section("🚛 Collection performance", "A quick view of today's field performance.")
    p1,p2=st.columns([1.1,1])
    with p1:
        st.markdown(f'<div class="performance-card"><div class="perf-row"><span>Collection completion</span><b>{collection_rate}%</b></div><div class="progress-track"><div class="progress-fill" style="width:{min(collection_rate,100)}%"></div></div><small>{collected_today} successful collections from {collections_today} recorded checks.</small></div><div class="performance-card"><div class="perf-row"><span>Segregation quality</span><b>{segregation_rate}%</b></div><div class="progress-track"><div class="progress-fill" style="width:{min(segregation_rate,100)}%"></div></div><small>{proper_today} collected homes passed the proper-segregation check.</small></div>', unsafe_allow_html=True)
    with p2:
        ward_rows=q("SELECT ward,COUNT(c.id) total,SUM(CASE WHEN c.collected=1 THEN 1 ELSE 0 END) collected FROM households h LEFT JOIN collections c ON h.id=c.household_id AND date(c.collection_date)=date(?) GROUP BY h.ward ORDER BY h.ward", (today,), True)
        if ward_rows:
            wdf=pd.DataFrame([dict(x) for x in ward_rows]).fillna(0); wdf["Completion %"]=((wdf["collected"]/wdf["total"].replace(0,1))*100).round(0)
            st.markdown("**Ward completion**"); st.bar_chart(wdf.set_index("ward")["Completion %"], height=220)

    section("🗺️ Community cleanliness", "Select a ward to see local dumping and complaint signals.")
    ward=st.selectbox("Ward", WARDS, key="admin_ward")
    dump_rows=q("SELECT d.location,d.description,d.status,d.created_at FROM dumping_reports d JOIN households h ON h.id=d.reporter_household_id WHERE d.status!='Cleaned' AND h.ward=? ORDER BY d.created_at DESC", (ward,), True)
    complaint_rows=q("SELECT c.category,c.location,c.status,c.created_at FROM complaints c JOIN households h ON h.id=c.household_id WHERE c.status!='Resolved' AND h.ward=? ORDER BY c.created_at DESC", (ward,), True)
    wc1,wc2=st.columns([1.2,1])
    with wc1:
        st.markdown(f'<div class="map-card"><div class="map-title">📍 {ward} cleanliness map</div><div class="map-grid"><div class="map-dot green">●<small>Clean</small></div><div class="map-dot green">●<small>Collection</small></div><div class="map-dot amber">●<small>Attention</small></div><div class="map-dot red">●<small>Reported</small></div><div class="map-dot green">●<small>Clean</small></div><div class="map-dot amber">●<small>Complaint</small></div></div><div class="map-note">Prototype area view · connect ward coordinates to a live map during deployment.</div></div>', unsafe_allow_html=True)
    with wc2:
        st.markdown(f"<div class='mini-title'>Open signals in {ward}</div>", unsafe_allow_html=True)
        st.markdown(f"<div class='signal-line'><span class='signal-dot red'></span><b>{len(dump_rows)}</b> dumping reports</div>", unsafe_allow_html=True)
        st.markdown(f"<div class='signal-line'><span class='signal-dot amber'></span><b>{len(complaint_rows)}</b> open complaints</div>", unsafe_allow_html=True)
        st.markdown(f"<div class='signal-line'><span class='signal-dot green'></span><b>{segregation_rate}%</b> proper segregation today</div>", unsafe_allow_html=True)

    section("🛠️ Complaint cases", "Move complaints through Pending → Assigned → In Progress → Resolved.")
    rows=q("SELECT id ID,household_id Household,category Category,description Description,location Location,status Status,created_at Date FROM complaints ORDER BY created_at DESC", fetch=True)
    if rows:
        df=pd.DataFrame([dict(x) for x in rows]); st.dataframe(df, hide_index=True, use_container_width=True)
        cc1,cc2,cc3=st.columns([1.4,1,1]); case_id=cc1.selectbox("Select case", df["ID"].tolist(), key="admin_case_select"); new_status=cc2.selectbox("Move case to", ["Pending","Assigned","In Progress","Resolved"], key="admin_case_status")
        if cc3.button("Update case", type="primary", use_container_width=True):
            q("UPDATE complaints SET status=? WHERE id=?", (new_status,case_id)); st.success("Complaint workflow updated."); st.rerun()
    else: empty_state("✅","No complaint cases","The municipal team has no reported collection problems right now.")

    section("📍 Illegal dumping reports", "Move community reports through Reported → Verified → Team Assigned → Cleaned.")
    rows=q("SELECT id ID,reporter_household_id Household,location Location,description Description,status Status,created_at Date FROM dumping_reports ORDER BY created_at DESC", fetch=True)
    if rows:
        df=pd.DataFrame([dict(x) for x in rows]); st.dataframe(df, hide_index=True, use_container_width=True)
        dc1,dc2=st.columns([1.5,1]); report_id=dc1.selectbox("Select dumping report", df["ID"].tolist(), key="admin_dump_select"); dump_status=dc2.selectbox("Update report", ["Reported","Verified","Team Assigned","Cleaned"], key="admin_dump_status")
        if st.button("Update dumping status", type="primary", key="admin_dump_update"):
            q("UPDATE dumping_reports SET status=? WHERE id=?", (dump_status,report_id)); st.success("Dumping report status updated."); st.rerun()
    else: empty_state("🌱","No active dumping reports","Community cleanliness reports will appear here when residents submit them.")

    section("🌱 Programme impact", "Measure whether the programme is improving behaviour and service quality.")
    earned=q("SELECT COALESCE(SUM(CASE WHEN points>0 THEN points ELSE 0 END),0) p FROM points_transactions", fetch=True)[0]["p"]
    verified_homes=q("SELECT COUNT(DISTINCT household_id) n FROM collections", fetch=True)[0]["n"]
    resolved_complaints=q("SELECT COUNT(*) n FROM complaints WHERE status='Resolved'", fetch=True)[0]["n"]
    cleaned_reports=q("SELECT COUNT(*) n FROM dumping_reports WHERE status='Cleaned'", fetch=True)[0]["n"]
    i1,i2,i3,i4=st.columns(4); i1.metric("Verified households",verified_homes); i2.metric("Green Points awarded",int(earned)); i3.metric("Complaints resolved",resolved_complaints); i4.metric("Dumping spots cleaned",cleaned_reports)

    section("📋 Recent field verifications", "Detailed records remain available for auditing and accountability.")
    rows=q("SELECT c.collection_date Date,c.household_id Household,c.collector_id Collector,CASE c.collected WHEN 1 THEN 'Collected' ELSE 'Not collected' END Collection,c.segregation Segregation FROM collections c ORDER BY c.created_at DESC LIMIT 30", fetch=True)
    if rows: st.dataframe(pd.DataFrame([dict(x) for x in rows]), hide_index=True, use_container_width=True)
    else: empty_state("🚛","No field records yet","Collector verifications will appear here.")

# -----------------------------------------------------------------------------
# NAVIGATION
# -----------------------------------------------------------------------------
def sidebar():
    with st.sidebar:
        st.markdown("# ♻️ Waste2Wallet")
        st.caption("Cleaner homes. Smarter cities.")
        st.divider()
        role = st.session_state.role
        if role == "Citizen":
            hid = current_user_hid()
            h = q("SELECT * FROM households WHERE id=?", (hid,), True)[0]
            st.markdown(f"**{h['owner']}**")
            st.caption(f"{hid} · {h['ward']}")
            items = [
                ("🏠", "Home", "Home"),
                ("♻️", "Waste collection", "Waste"),
                ("👨‍👩‍👧", "Household", "Household"),
                ("📍", "Community", "Community"),
                ("🔄", "Reuse & recycle", "Recycle"),
                ("🎁", "Rewards", "Rewards"),
                ("🛠️", "Complaints", "Complaints"),
            ]
        elif role == "Collector":
            items = [("📊", "Worker dashboard", "Collector")]
        else:
            items = [("🏛️", "Municipal dashboard", "Admin")]
        for icon, label, key in items:
            if st.button(f"{icon}  {label}", use_container_width=True, key="nav_" + key):
                st.session_state.page = key
                st.rerun()
        st.divider()
        if st.button("↩ Log out", use_container_width=True):
            for k in ["logged", "role", "household_id", "collector_id", "page", "scan_hid", "collector_focus", "admin_focus", "admin_household"]:
                st.session_state.pop(k, None)
            st.rerun()


def main():
    init_db()
    css()
    if not st.session_state.get("logged"):
        login()
        return
    sidebar()
    page = st.session_state.get("page", "Home")
    if page == "Home": citizen()
    elif page == "Waste": waste_page()
    elif page == "Household": household_page()
    elif page == "Community": community()
    elif page == "Recycle": recycle()
    elif page == "Rewards": rewards()
    elif page == "Complaints": complaints()
    elif page == "Collector": collector()
    elif page == "Admin": admin()


if __name__ == "__main__":
    main()
