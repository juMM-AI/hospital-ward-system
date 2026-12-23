# -*- coding: utf-8 -*-
"""医院病房管理系统 · 可运行 Web 演示版（Flask + SQLite）"""
import re
from datetime import datetime, timedelta
from functools import wraps

from flask import Flask, flash, g, redirect, render_template, request, session, url_for
from werkzeug.security import check_password_hash

from db import (
    DB_PATH, DEMO_USERS, NAV_ITEMS, ROLE_LABELS, ROLE_PERMS,
    can_access, close_db, gen_no, get_db, init_db, log_action, now_str,
)

app = Flask(__name__)
app.config["SECRET_KEY"] = "ward-demo-secret-key-2026"
app.config["JSON_AS_ASCII"] = False
app.teardown_appcontext(close_db)

init_db()

ORDER_STATUSES = ["待审核", "待校对", "待执行", "已完成", "已驳回", "已停止"]
FEE_PRICES = {"药品": 86.5, "检验": 68.0, "检查": 220.0, "治疗": 120.0, "护理": 45.0, "手术": 800.0, "其他": 50.0}


# --------------------------------------------------------------------------
# 权限与通用辅助
# --------------------------------------------------------------------------
def module_required(module):
    def decorator(fn):
        @wraps(fn)
        def wrapper(*args, **kwargs):
            user = session.get("user")
            if not user:
                flash("请先登录后再访问", "warning")
                return redirect(url_for("login", next=request.path))
            if not can_access(user["role"], module):
                flash("当前角色无权访问该模块", "error")
                return redirect(url_for("dashboard"))
            return fn(*args, **kwargs)
        return wrapper
    return decorator


def ensure_role(*roles):
    user = session.get("user") or {}
    if user.get("role") not in roles:
        flash("当前角色无权执行该操作", "error")
        return False
    return True


def back(default_endpoint="dashboard", **kwargs):
    return redirect(request.referrer or url_for(default_endpoint, **kwargs))


def staff_id():
    user = session.get("user") or {}
    return user.get("staff_id") or 1


@app.context_processor
def inject_globals():
    user = session.get("user")
    nav_items = []
    badges = {"orders": 0, "critical": 0}
    if user:
        nav_items = [
            {"module": m, "label": label, "url": url, "mark": mark}
            for m, label, url, mark in NAV_ITEMS
            if can_access(user["role"], m)
        ]
        db = get_db()
        badges["orders"] = db.execute(
            "SELECT COUNT(*) FROM orders WHERE status IN ('待审核','待校对','待执行')"
        ).fetchone()[0]
        badges["critical"] = db.execute(
            "SELECT COUNT(*) FROM critical_values WHERE status != '已反馈'"
        ).fetchone()[0]
    return {
        "current_user": user,
        "nav_items": nav_items,
        "badges": badges,
        "role_labels": ROLE_LABELS,
        "now_text": now_str(),
        "order_statuses": ORDER_STATUSES,
    }


# --------------------------------------------------------------------------
# 登录 / 登出 / 工作台
# --------------------------------------------------------------------------
@app.route("/")
def index():
    return redirect(url_for("dashboard") if session.get("user") else url_for("login"))


@app.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        username = request.form.get("username", "").strip()
        password = request.form.get("password", "")
        db = get_db()
        user = db.execute("SELECT * FROM users WHERE username=?", (username,)).fetchone()
        if not user or user["status"] != "启用" or not check_password_hash(user["password_hash"], password):
            flash("用户名或密码错误，请重试", "error")
            return render_template("login.html", demo_users=DEMO_USERS, username=username), 401
        session["user"] = {
            "user_id": user["user_id"],
            "username": user["username"],
            "display_name": user["display_name"],
            "role": user["role"],
            "role_label": user["role_label"],
            "staff_id": user["staff_id"],
        }
        log_action("系统", "登录", user["user_id"], f"{user['role_label']} 登录系统")
        db.commit()
        flash(f"欢迎回来，{user['display_name']}", "success")
        return redirect(request.args.get("next") or url_for("dashboard"))
    return render_template("login.html", demo_users=DEMO_USERS)


@app.route("/logout")
def logout():
    if session.get("user"):
        log_action("系统", "退出登录", session["user"]["user_id"], "用户退出系统")
        get_db().commit()
    session.clear()
    flash("已安全退出", "success")
    return redirect(url_for("login"))


@app.route("/dashboard")
@module_required("dashboard")
def dashboard():
    db = get_db()
    bed_stats = {r["status"]: r["n"] for r in db.execute("SELECT status, COUNT(*) n FROM beds GROUP BY status")}
    total_beds = sum(bed_stats.values())
    inpatient_count = db.execute("SELECT COUNT(*) FROM admissions WHERE patient_status IN ('在院','待出院')").fetchone()[0]
    pending_orders = db.execute("SELECT COUNT(*) FROM orders WHERE status IN ('待审核','待校对','待执行')").fetchone()[0]
    pending_critical = db.execute("SELECT COUNT(*) FROM critical_values WHERE status != '已反馈'").fetchone()[0]
    low_balance = db.execute(
        "SELECT COUNT(*) FROM admissions WHERE patient_status IN ('在院','待出院') AND prepay_balance < 1000"
    ).fetchone()[0]
    pending_followup = db.execute("SELECT COUNT(*) FROM followup_records WHERE status='待随访'").fetchone()[0]

    order_counts = {r["status"]: r["n"] for r in db.execute("SELECT status, COUNT(*) n FROM orders GROUP BY status")}
    patients = db.execute(
        """SELECT a.*, p.name patient_name, p.gender, p.insurance_type, w.ward_name,
                  b.room_no, b.bed_no, s.name doctor_name,
                  (SELECT COALESCE(SUM(amount),0) FROM fee_details f
                    WHERE f.admission_id=a.admission_id AND f.status='已计费') AS bill_total,
                  EXISTS(SELECT 1 FROM settlements st WHERE st.admission_id=a.admission_id AND st.status='已结算') AS settled
           FROM admissions a
           JOIN patients p ON p.patient_id=a.patient_id
           JOIN wards w ON w.ward_id=a.ward_id
           LEFT JOIN beds b ON b.bed_id=a.bed_id
           LEFT JOIN staff s ON s.staff_id=a.doctor_id
           WHERE a.patient_status IN ('在院','待出院')
           ORDER BY a.admission_time DESC"""
    ).fetchall()
    criticals = db.execute(
        """SELECT c.*, p.name patient_name, a.admission_no
           FROM critical_values c JOIN admissions a ON a.admission_id=c.admission_id
           JOIN patients p ON p.patient_id=a.patient_id
           WHERE c.status != '已反馈' ORDER BY c.found_time DESC LIMIT 4"""
    ).fetchall()
    followups = db.execute(
        """SELECT f.*, p.name patient_name, a.admission_no
           FROM followup_records f JOIN discharge_records d ON d.discharge_id=f.discharge_id
           JOIN admissions a ON a.admission_id=d.admission_id JOIN patients p ON p.patient_id=a.patient_id
           WHERE f.status='待随访' ORDER BY f.plan_time LIMIT 4"""
    ).fetchall()
    logs = []
    if can_access(session["user"]["role"], "audit") or session["user"]["role"] == "doctor":
        logs = db.execute("SELECT * FROM audit_logs ORDER BY log_id DESC LIMIT 6").fetchall()
    occupancy = round(bed_stats.get("占用", 0) / total_beds * 100, 1) if total_beds else 0
    return render_template(
        "dashboard.html",
        bed_stats=bed_stats, total_beds=total_beds, occupancy=occupancy,
        inpatient_count=inpatient_count, pending_orders=pending_orders,
        pending_critical=pending_critical, low_balance=low_balance,
        pending_followup=pending_followup, order_counts=order_counts,
        patients=patients, criticals=criticals, followups=followups, logs=logs,
    )


# --------------------------------------------------------------------------
# 患者与入院登记
# --------------------------------------------------------------------------
def fetch_patients(db):
    return db.execute(
        """SELECT p.*, a.admission_id, a.admission_no, a.patient_status, a.admission_time,
                  w.ward_name, b.room_no, b.bed_no, s.name AS doctor_name
           FROM patients p
           LEFT JOIN admissions a ON a.patient_id=p.patient_id AND a.patient_status IN ('在院','待出院')
           LEFT JOIN wards w ON w.ward_id=a.ward_id
           LEFT JOIN beds b ON b.bed_id=a.bed_id
           LEFT JOIN staff s ON s.staff_id=a.doctor_id
           ORDER BY p.patient_id DESC"""
    ).fetchall()


def fetch_available_beds(db):
    return db.execute(
        """SELECT b.bed_id, b.room_no, b.bed_no, b.bed_type, w.ward_id, w.ward_name, d.dept_id, d.dept_name
           FROM beds b JOIN wards w ON w.ward_id=b.ward_id
           JOIN departments d ON d.dept_id=w.dept_id
           WHERE b.status='空闲' ORDER BY w.ward_id, b.room_no, b.bed_no"""
    ).fetchall()


@app.route("/patients")
@module_required("patients")
def patients():
    db = get_db()
    patient_rows = fetch_patients(db)
    active = db.execute(
        """SELECT a.*, p.name patient_name, p.gender, p.allergy_history, p.insurance_type,
                  w.ward_name, b.room_no, b.bed_no, s.name doctor_name, d.dept_name,
                  (SELECT COALESCE(SUM(amount),0) FROM fee_details f
                    WHERE f.admission_id=a.admission_id AND f.status='已计费') AS bill_total,
                  EXISTS(SELECT 1 FROM settlements st WHERE st.admission_id=a.admission_id AND st.status='已结算') AS settled
           FROM admissions a JOIN patients p ON p.patient_id=a.patient_id
           JOIN wards w ON w.ward_id=a.ward_id JOIN departments d ON d.dept_id=a.dept_id
           LEFT JOIN beds b ON b.bed_id=a.bed_id LEFT JOIN staff s ON s.staff_id=a.doctor_id
           WHERE a.patient_status IN ('在院','待出院')
           ORDER BY a.admission_time DESC"""
    ).fetchall()
    doctors = db.execute("SELECT * FROM staff WHERE role_type='医生' ORDER BY staff_id").fetchall()
    beds = fetch_available_beds(db)
    recent = db.execute(
        """SELECT a.*, p.name patient_name, w.ward_name, b.room_no, b.bed_no
           FROM admissions a JOIN patients p ON p.patient_id=a.patient_id
           JOIN wards w ON w.ward_id=a.ward_id LEFT JOIN beds b ON b.bed_id=a.bed_id
           ORDER BY a.admission_id DESC LIMIT 8"""
    ).fetchall()
    return render_template(
        "patients.html", patients=patient_rows, active=active, doctors=doctors,
        available_beds=beds, recent_admissions=recent,
    )


@app.route("/patients/create", methods=["POST"])
@module_required("patients")
def patient_create():
    if not ensure_role("admin", "doctor", "cashier"):
        return back("patients")
    db = get_db()
    name = request.form.get("name", "").strip()
    gender = request.form.get("gender", "男")
    if not name:
        flash("请填写患者姓名", "error")
        return back("patients")
    count = db.execute("SELECT COUNT(*) FROM patients").fetchone()[0]
    year = datetime.now().strftime("%Y")
    mrn = f"MR{year}{count + 1:04d}"
    while db.execute("SELECT 1 FROM patients WHERE medical_record_no=?", (mrn,)).fetchone():
        count += 1
        mrn = f"MR{year}{count + 1:04d}"
    cur = db.execute(
        """INSERT INTO patients(medical_record_no, name, gender, birth_date, id_no, phone, blood_type,
                              allergy_history, insurance_type, status, created_at)
           VALUES (?,?,?,?,?,?,?,?,?, '正常', ?)""",
        (mrn, name, gender, request.form.get("birth_date") or None, request.form.get("id_no", "").strip() or None,
         request.form.get("phone", "").strip() or None, request.form.get("blood_type") or None,
         request.form.get("allergy_history", "").strip() or "无",
         request.form.get("insurance_type", "居民医保"), now_str()),
    )
    log_action("患者管理", "新建患者主索引", cur.lastrowid, f"建档 {name}，病案号 {mrn}")
    db.commit()
    flash(f"患者建档成功：{name}（病案号 {mrn}）", "success")
    return redirect(url_for("patients"))


@app.route("/admissions/create", methods=["POST"])
@module_required("patients")
def admission_create():
    if not ensure_role("admin", "doctor", "cashier"):
        return back("patients")
    db = get_db()
    try:
        patient_id = int(request.form.get("patient_id", 0))
        bed_id = int(request.form.get("bed_id", 0))
        doctor_id = int(request.form.get("doctor_id", 0))
    except ValueError:
        flash("请选择患者、床位与主管医生", "error")
        return back("patients")
    diagnosis = request.form.get("admission_diagnosis", "").strip() or "待完善"
    if not patient_id or not bed_id:
        flash("请选择患者与可用床位", "error")
        return back("patients")
    patient = db.execute("SELECT * FROM patients WHERE patient_id=?", (patient_id,)).fetchone()
    if not patient:
        flash("患者不存在", "error")
        return back("patients")
    active = db.execute(
        "SELECT admission_no FROM admissions WHERE patient_id=? AND patient_status IN ('在院','待出院')",
        (patient_id,),
    ).fetchone()
    if active:
        flash(f"该患者已存在有效住院（{active['admission_no']}），不能重复登记", "error")
        return back("patients")
    bed = db.execute(
        """SELECT b.*, w.dept_id, w.ward_name FROM beds b JOIN wards w ON w.ward_id=b.ward_id WHERE b.bed_id=?""",
        (bed_id,),
    ).fetchone()
    if not bed or bed["status"] != "空闲":
        flash("所选床位已被占用或不可用，请刷新后重新选择", "error")
        return back("patients")
    try:
        prepay = float(request.form.get("prepay_amount", "0") or 0)
        prepay = max(prepay, 0)
    except ValueError:
        prepay = 0
    admission_no = gen_no("ADM")
    db.execute("BEGIN IMMEDIATE")
    cur = db.execute(
        """INSERT INTO admissions(admission_no, patient_id, dept_id, ward_id, bed_id, doctor_id, nurse_id,
                                  admission_type, admission_diagnosis, admission_time, patient_status,
                                  prepay_balance, total_cost, insurance_flag)
           VALUES (?,?,?,?,?,?,?,?,?,?, '在院', ?, 0, ?)""",
        (admission_no, patient_id, bed["dept_id"], bed["ward_id"], bed_id, doctor_id or 1, 3,
         request.form.get("admission_type", "门诊"), diagnosis, now_str(), prepay,
         1 if request.form.get("insurance_flag") else 0),
    )
    admission_id = cur.lastrowid
    updated = db.execute(
        "UPDATE beds SET status='占用', current_admission_id=? WHERE bed_id=? AND status='空闲'",
        (admission_id, bed_id),
    )
    if updated.rowcount != 1:
        db.rollback()
        flash("床位分配冲突：该床位刚刚被占用，请重新选择", "error")
        return back("patients")
    if prepay > 0:
        db.execute(
            "INSERT INTO prepay_records(admission_id, prepay_no, amount, pay_method, pay_time, cashier_id, remark) "
            "VALUES (?,?,?,?,?,?,?)",
            (admission_id, gen_no("PP"), prepay, request.form.get("pay_method", "银行卡"),
             now_str(), staff_id(), "入院预交金"),
        )
    log_action("入院管理", "办理入院并分配床位", admission_id,
               f"患者 {patient['name']}，住院号 {admission_no}，床位 {bed['ward_name']} {bed['room_no']}-{bed['bed_no']}，预交金 {prepay:.2f} 元")
    db.commit()
    flash(f"入院登记成功：{patient['name']}，住院号 {admission_no}，已分配 {bed['ward_name']} {bed['room_no']}-{bed['bed_no']}", "success")
    return redirect(url_for("patients"))


# --------------------------------------------------------------------------
# 床位管理
# --------------------------------------------------------------------------
@app.route("/beds")
@module_required("beds")
def beds():
    db = get_db()
    rows = db.execute(
        """SELECT b.*, w.ward_name, d.dept_name, d.dept_id,
                  a.admission_no, a.admission_id, a.patient_status, p.name patient_name, p.gender
           FROM beds b JOIN wards w ON w.ward_id=b.ward_id JOIN departments d ON d.dept_id=w.dept_id
           LEFT JOIN admissions a ON a.admission_id=b.current_admission_id
           LEFT JOIN patients p ON p.patient_id=a.patient_id
           ORDER BY w.ward_id, b.room_no, b.bed_no"""
    ).fetchall()
    wards = []
    ward_map = {}
    for r in rows:
        wid = r["ward_id"]
        if wid not in ward_map:
            ward_map[wid] = {
                "ward_id": wid, "ward_name": r["ward_name"], "dept_name": r["dept_name"],
                "beds": [], "total": 0,
            }
            wards.append(ward_map[wid])
        ward_map[wid]["beds"].append(r)
        ward_map[wid]["total"] += 1
    stats = {r["status"]: r["n"] for r in db.execute("SELECT status, COUNT(*) n FROM beds GROUP BY status")}
    total = sum(stats.values())
    return render_template("beds.html", wards=wards, stats=stats, total=total,
                           free=stats.get("空闲", 0), occupied=stats.get("占用", 0))


@app.route("/beds/action", methods=["POST"])
@module_required("beds")
def bed_action():
    db = get_db()
    bed_id = request.form.get("bed_id", type=int)
    action = request.form.get("action")
    bed = db.execute("SELECT * FROM beds WHERE bed_id=?", (bed_id,)).fetchone()
    if not bed:
        flash("床位不存在", "error")
        return back("beds")
    label = f"{bed['room_no']}-{bed['bed_no']}"
    now = now_str()
    if action == "clean_done" and bed["status"] == "待清洁":
        if not ensure_role("admin", "nurse"):
            return back("beds")
        db.execute("UPDATE beds SET status='空闲' WHERE bed_id=?", (bed_id,))
        log_action("床位管理", "终末消毒完成", bed_id, f"床位 {label} 完成终末消毒，状态：待清洁 → 空闲")
        flash(f"床位 {label} 已消毒，恢复为空闲", "success")
    elif action == "repair_start" and bed["status"] == "空闲":
        if not ensure_role("admin", "nurse"):
            return back("beds")
        db.execute("UPDATE beds SET status='维修' WHERE bed_id=?", (bed_id,))
        log_action("床位管理", "床位报修", bed_id, f"床位 {label} 状态：空闲 → 维修")
        flash(f"床位 {label} 已转为维修状态", "success")
    elif action == "repair_done" and bed["status"] == "维修":
        if not ensure_role("admin", "nurse"):
            return back("beds")
        db.execute("UPDATE beds SET status='空闲' WHERE bed_id=?", (bed_id,))
        log_action("床位管理", "维修完成", bed_id, f"床位 {label} 状态：维修 → 空闲")
        flash(f"床位 {label} 维修完成，恢复空闲", "success")
    elif action == "stop" and bed["status"] == "空闲":
        if not ensure_role("admin",):
            return back("beds")
        db.execute("UPDATE beds SET status='停用' WHERE bed_id=?", (bed_id,))
        log_action("床位管理", "停用床位", bed_id, f"床位 {label} 状态：空闲 → 停用")
        flash(f"床位 {label} 已停用", "success")
    elif action == "enable" and bed["status"] == "停用":
        if not ensure_role("admin",):
            return back("beds")
        db.execute("UPDATE beds SET status='空闲' WHERE bed_id=?", (bed_id,))
        log_action("床位管理", "重新启用床位", bed_id, f"床位 {label} 状态：停用 → 空闲")
        flash(f"床位 {label} 已重新启用", "success")
    else:
        flash("当前床位状态不允许该操作，或当前角色无权操作", "error")
        return back("beds")
    db.commit()
    return back("beds")


# --------------------------------------------------------------------------
# 医嘱闭环
# --------------------------------------------------------------------------
def fetch_active_admissions(db):
    return db.execute(
        """SELECT a.*, p.name patient_name, p.allergy_history, p.gender, w.ward_name,
                  b.room_no, b.bed_no, s.name doctor_name
           FROM admissions a JOIN patients p ON p.patient_id=a.patient_id
           JOIN wards w ON w.ward_id=a.ward_id LEFT JOIN beds b ON b.bed_id=a.bed_id
           LEFT JOIN staff s ON s.staff_id=a.doctor_id
           WHERE a.patient_status IN ('在院','待出院') ORDER BY a.admission_time DESC"""
    ).fetchall()


@app.route("/orders")
@module_required("orders")
def orders():
    db = get_db()
    status_filter = request.args.get("status", "").strip()
    admission_filter = request.args.get("admission_id", type=int)
    sql = """SELECT o.*, a.admission_no, a.patient_id, a.ward_id, b.room_no, b.bed_no, w.ward_name,
                    p.name patient_name, p.allergy_history, d.name doctor_name, n.name verifier_name
             FROM orders o JOIN admissions a ON a.admission_id=o.admission_id
             JOIN patients p ON p.patient_id=a.patient_id
             JOIN wards w ON w.ward_id=a.ward_id LEFT JOIN beds b ON b.bed_id=a.bed_id
             LEFT JOIN staff d ON d.staff_id=o.doctor_id
             LEFT JOIN staff n ON n.staff_id=o.verify_nurse_id
             WHERE 1=1"""
    params = []
    if status_filter in ORDER_STATUSES:
        sql += " AND o.status=?"
        params.append(status_filter)
    if admission_filter:
        sql += " AND o.admission_id=?"
        params.append(admission_filter)
    sql += " ORDER BY o.created_at DESC, o.order_id DESC"
    rows = db.execute(sql, params).fetchall()
    counts = {r["status"]: r["n"] for r in db.execute("SELECT status, COUNT(*) n FROM orders GROUP BY status")}
    active = fetch_active_admissions(db)
    role = session["user"]["role"]
    return render_template(
        "orders.html", orders=rows, counts=counts, active=active,
        status_filter=status_filter, admission_filter=admission_filter,
        role=role, can_create=role in ("admin", "doctor"),
    )


@app.route("/orders/create", methods=["POST"])
@module_required("orders")
def order_create():
    if not ensure_role("admin", "doctor"):
        return back("orders")
    db = get_db()
    admission_id = request.form.get("admission_id", type=int)
    order_type = request.form.get("order_type", "长期")
    category = request.form.get("order_category", "药品")
    content = request.form.get("order_content", "").strip()
    priority = request.form.get("priority", "常规")
    if not admission_id or not content:
        flash("请选择在院患者并填写医嘱内容", "error")
        return back("orders")
    admission = db.execute(
        """SELECT a.*, p.name patient_name, p.allergy_history FROM admissions a
           JOIN patients p ON p.patient_id=a.patient_id WHERE a.admission_id=?""",
        (admission_id,),
    ).fetchone()
    if not admission or admission["patient_status"] not in ("在院", "待出院"):
        flash("只能为在院患者开立医嘱", "error")
        return back("orders")
    # 系统合理用药校验：药品医嘱与过敏史匹配时拦截
    allergy = (admission["allergy_history"] or "").strip()
    if category == "药品" and allergy and allergy not in ("无", "否认", "不详"):
        terms = [t for t in re.split(r"[，,、;；/\s]+", allergy) if t and t not in ("无", "否认")]
        for term in terms:
            if term in content:
                flash(f"系统校验拦截：患者 {admission['patient_name']} 过敏史为「{allergy}」，医嘱包含「{term}」，禁止提交。", "error")
                return back("orders")
    order_no = gen_no("ORD")
    cur = db.execute(
        """INSERT INTO orders(order_no, admission_id, order_type, order_category, order_content, doctor_id,
                              priority, status, created_at, signed_at)
           VALUES (?,?,?,?,?,?,?, '待审核', ?, ?)""",
        (order_no, admission_id, order_type, category, content, staff_id(), priority, now_str(), now_str()),
    )
    log_action("医嘱管理", "开立医嘱", cur.lastrowid,
               f"患者 {admission['patient_name']}，{order_type} {category} 医嘱：{content}（{priority}）")
    db.commit()
    flash(f"医嘱已开立并电子签名：{order_no}，等待药师审方", "success")
    return back("orders")


@app.route("/orders/action", methods=["POST"])
@module_required("orders")
def order_action():
    db = get_db()
    order_id = request.form.get("order_id", type=int)
    action = request.form.get("action")
    reason = request.form.get("reason", "").strip()
    order = db.execute(
        """SELECT o.*, a.patient_id, p.name patient_name FROM orders o
           JOIN admissions a ON a.admission_id=o.admission_id
           JOIN patients p ON p.patient_id=a.patient_id WHERE o.order_id=?""",
        (order_id,),
    ).fetchone()
    if not order:
        flash("医嘱不存在", "error")
        return back("orders")
    role = session["user"]["role"]
    now = now_str()
    msg = ""
    if action == "approve":
        if role not in ("admin", "pharmacist"):
            flash("只有药房药师（或管理员）可以审方", "error")
            return back("orders")
        if order["status"] != "待审核":
            flash("只有待审核医嘱可以审方通过", "error")
            return back("orders")
        db.execute("UPDATE orders SET status='待校对' WHERE order_id=?", (order_id,))
        log_action("医嘱管理", "药师审方通过", order_id, f"医嘱 {order['order_no']}：待审核 → 待校对")
        msg = f"医嘱 {order['order_no']} 审方通过，已进入护士校对"
    elif action == "reject":
        if role not in ("admin", "pharmacist"):
            flash("只有药房药师（或管理员）可以驳回医嘱", "error")
            return back("orders")
        if order["status"] != "待审核":
            flash("只有待审核医嘱可以驳回", "error")
            return back("orders")
        db.execute("UPDATE orders SET status='已驳回', reject_reason=? WHERE order_id=?",
                   (reason or "审方不通过，请修改后重新提交", order_id))
        log_action("医嘱管理", "药师审方驳回", order_id, f"医嘱 {order['order_no']}：待审核 → 已驳回，原因：{reason or '审方不通过'}")
        msg = f"医嘱 {order['order_no']} 已驳回，医生可修改后重新提交"
    elif action == "verify":
        if role not in ("admin", "nurse"):
            flash("只有病区护士（或管理员）可以校对医嘱", "error")
            return back("orders")
        if order["status"] != "待校对":
            flash("只有待校对医嘱可以校对通过", "error")
            return back("orders")
        db.execute("UPDATE orders SET status='待执行', verify_nurse_id=? WHERE order_id=?", (staff_id(), order_id))
        log_action("医嘱管理", "护士校对通过", order_id, f"医嘱 {order['order_no']}：待校对 → 待执行，护士 {session['user']['display_name']}")
        msg = f"医嘱 {order['order_no']} 校对通过，已生成执行任务"
    elif action == "execute":
        if role not in ("admin", "nurse"):
            flash("只有病区护士（或管理员）可以执行医嘱", "error")
            return back("orders")
        if order["status"] != "待执行":
            flash("只有待执行医嘱可以执行", "error")
            return back("orders")
        price = FEE_PRICES.get(order["order_category"], 50.0)
        db.execute("BEGIN IMMEDIATE")
        db.execute("UPDATE orders SET status='已完成', executed_at=? WHERE order_id=? AND status='待执行'", (now, order_id))
        db.execute(
            """INSERT INTO fee_details(admission_id, order_id, fee_type, item_name, qty, unit_price, amount, charge_time, operator_id, status)
               VALUES (?,?,?,?,?,?,?,?,?, '已计费')""",
            (order["admission_id"], order_id, order["order_category"], order["order_content"][:80], 1, price, price, now, staff_id()),
        )
        db.execute("UPDATE admissions SET total_cost = total_cost + ? WHERE admission_id=?", (price, order["admission_id"]))
        log_action("医嘱管理", "执行医嘱并自动计费", order_id,
                   f"患者 {order['patient_name']}，医嘱 {order['order_no']} 执行完成，自动计费 {price:.2f} 元")
        db.commit()
        msg = f"医嘱 {order['order_no']} 执行完成，已自动计费 {price:.2f} 元"
    elif action == "stop":
        if role not in ("admin", "doctor"):
            flash("只有医生（或管理员）可以停止医嘱", "error")
            return back("orders")
        if order["status"] not in ("待审核", "待校对", "待执行"):
            flash("当前医嘱状态不允许停止", "error")
            return back("orders")
        db.execute("UPDATE orders SET status='已停止', stop_reason=? WHERE order_id=?", (reason or "医生停止医嘱", order_id))
        log_action("医嘱管理", "停止医嘱", order_id, f"医嘱 {order['order_no']}：{order['status']} → 已停止，原因：{reason or '医生停止医嘱'}")
        msg = f"医嘱 {order['order_no']} 已停止"
    elif action == "resubmit":
        if role not in ("admin", "doctor"):
            flash("只有医生（或管理员）可以重新提交医嘱", "error")
            return back("orders")
        if order["status"] != "已驳回":
            flash("只有已驳回医嘱可以重新提交", "error")
            return back("orders")
        db.execute("UPDATE orders SET status='待审核', reject_reason=NULL, signed_at=? WHERE order_id=?", (now, order_id))
        log_action("医嘱管理", "修改后重新提交", order_id, f"医嘱 {order['order_no']}：已驳回 → 待审核")
        msg = f"医嘱 {order['order_no']} 已重新提交审方"
    else:
        flash("未知操作", "error")
        return back("orders")
    db.commit()
    flash(msg, "success")
    return back("orders")


# --------------------------------------------------------------------------
# 护理评估与生命体征
# --------------------------------------------------------------------------
@app.route("/nursing")
@module_required("nursing")
def nursing():
    db = get_db()
    active = fetch_active_admissions(db)
    assessments = db.execute(
        """SELECT na.*, a.admission_no, p.name patient_name, w.ward_name, b.room_no, b.bed_no, s.name assessor_name
           FROM nursing_assessments na JOIN admissions a ON a.admission_id=na.admission_id
           JOIN patients p ON p.patient_id=a.patient_id JOIN wards w ON w.ward_id=a.ward_id
           LEFT JOIN beds b ON b.bed_id=a.bed_id LEFT JOIN staff s ON s.staff_id=na.assessor_id
           ORDER BY na.assess_time DESC, na.assessment_id DESC LIMIT 30"""
    ).fetchall()
    vitals = db.execute(
        """SELECT v.*, a.admission_no, p.name patient_name, w.ward_name, b.room_no, b.bed_no, s.name recorder_name
           FROM vital_signs v JOIN admissions a ON a.admission_id=v.admission_id
           JOIN patients p ON p.patient_id=a.patient_id JOIN wards w ON w.ward_id=a.ward_id
           LEFT JOIN beds b ON b.bed_id=a.bed_id LEFT JOIN staff s ON s.staff_id=v.recorder_id
           ORDER BY v.record_time DESC, v.vital_id DESC LIMIT 20"""
    ).fetchall()
    high_risk = sum(1 for a in assessments[:10] if a["risk_level"] in ("中风险", "高风险", "极高风险"))
    return render_template("nursing.html", active=active, assessments=assessments,
                           vitals=vitals, high_risk=high_risk,
                           role=session["user"]["role"])


@app.route("/nursing/assessment", methods=["POST"])
@module_required("nursing")
def nursing_assessment_create():
    if not ensure_role("admin", "nurse"):
        return back("nursing")
    db = get_db()
    admission_id = request.form.get("admission_id", type=int)
    assess_type = request.form.get("assess_type", "入院评估")
    risk_level = request.form.get("risk_level", "低风险")
    measures = request.form.get("measures", "").strip()
    try:
        score = float(request.form.get("total_score", "0") or 0)
    except ValueError:
        score = 0
    admission = db.execute("SELECT admission_id FROM admissions WHERE admission_id=? AND patient_status IN ('在院','待出院')",
                           (admission_id,)).fetchone()
    if not admission:
        flash("请选择在院患者", "error")
        return back("nursing")
    cur = db.execute(
        "INSERT INTO nursing_assessments(admission_id, assess_type, total_score, risk_level, measures, assessor_id, assess_time) "
        "VALUES (?,?,?,?,?,?,?)",
        (admission_id, assess_type, score, risk_level, measures or "按护理常规执行", staff_id(), now_str()),
    )
    log_action("护理管理", "完成护理评估", cur.lastrowid,
               f"住院 {admission_id}，{assess_type}，得分 {score:g}，风险等级：{risk_level}")
    db.commit()
    flash(f"护理评估已保存：{assess_type}（{risk_level}）", "success")
    return back("nursing")


@app.route("/nursing/vital", methods=["POST"])
@module_required("nursing")
def nursing_vital_create():
    if not ensure_role("admin", "nurse"):
        return back("nursing")
    db = get_db()
    admission_id = request.form.get("admission_id", type=int)
    admission = db.execute("SELECT admission_id FROM admissions WHERE admission_id=? AND patient_status IN ('在院','待出院')",
                           (admission_id,)).fetchone()
    if not admission:
        flash("请选择在院患者", "error")
        return back("nursing")
    def num(name, cast=float):
        v = request.form.get(name, "").strip()
        if v == "":
            return None
        try:
            return cast(v)
        except ValueError:
            return None
    temp = num("temperature")
    pulse = num("pulse", int)
    resp = num("respiration", int)
    sbp = num("systolic_bp", int)
    dbp = num("diastolic_bp", int)
    spo2 = num("spo2")
    cur = db.execute(
        "INSERT INTO vital_signs(admission_id, record_time, temperature, pulse, respiration, systolic_bp, diastolic_bp, spo2, recorder_id) "
        "VALUES (?,?,?,?,?,?,?,?,?)",
        (admission_id, now_str(), temp, pulse, resp, sbp, dbp, spo2, staff_id()),
    )
    flags = []
    if temp is not None and temp >= 38.0:
        flags.append("体温异常")
    if spo2 is not None and spo2 < 93:
        flags.append("血氧偏低")
    if sbp is not None and sbp < 90:
        flags.append("血压偏低")
    log_action("护理管理", "记录生命体征", cur.lastrowid,
               f"住院 {admission_id}：T {temp if temp is not None else '-'}℃，P {pulse if pulse is not None else '-'}，"
               f"R {resp if resp is not None else '-'}，BP {sbp if sbp is not None else '-'}/{dbp if dbp is not None else '-'}，SpO2 {spo2 if spo2 is not None else '-'}%"
               + (f"，预警：{'、'.join(flags)}" if flags else ""))
    db.commit()
    if flags:
        flash(f"生命体征已记录，系统预警：{'、'.join(flags)}，请及时关注", "warning")
    else:
        flash("生命体征已记录", "success")
    return back("nursing")


# --------------------------------------------------------------------------
# 危急值闭环
# --------------------------------------------------------------------------
@app.route("/critical")
@module_required("critical")
def critical():
    db = get_db()
    active = fetch_active_admissions(db)
    rows = db.execute(
        """SELECT c.*, a.admission_no, p.name patient_name, w.ward_name, b.room_no, b.bed_no
           FROM critical_values c JOIN admissions a ON a.admission_id=c.admission_id
           JOIN patients p ON p.patient_id=a.patient_id JOIN wards w ON w.ward_id=a.ward_id
           LEFT JOIN beds b ON b.bed_id=a.bed_id
           ORDER BY c.found_time DESC, c.critical_id DESC"""
    ).fetchall()
    pending = sum(1 for r in rows if r["status"] != "已反馈")
    return render_template("critical.html", active=active, criticals=rows,
                           pending=pending, role=session["user"]["role"])


@app.route("/critical/create", methods=["POST"])
@module_required("critical")
def critical_create():
    if not ensure_role("admin", "qa", "nurse"):
        return back("critical")
    db = get_db()
    admission_id = request.form.get("admission_id", type=int)
    item_name = request.form.get("item_name", "").strip()
    result_value = request.form.get("result_value", "").strip()
    if not admission_id or not item_name or not result_value:
        flash("请选择患者并填写危急值项目与结果", "error")
        return back("critical")
    admission = db.execute("SELECT admission_id FROM admissions WHERE admission_id=? AND patient_status IN ('在院','待出院')",
                           (admission_id,)).fetchone()
    if not admission:
        flash("请选择在院患者", "error")
        return back("critical")
    cur = db.execute(
        "INSERT INTO critical_values(admission_id, item_name, result_value, reporter, found_time, status) VALUES (?,?,?,?,?, '待通知')",
        (admission_id, item_name, result_value, request.form.get("reporter", "检验科 LIS").strip() or "检验科 LIS", now_str()),
    )
    log_action("危急值管理", "登记危急值", cur.lastrowid,
               f"住院 {admission_id}：{item_name} {result_value}，状态：待通知")
    db.commit()
    flash("危急值已登记，请立即通过电话+系统双通道通知临床", "warning")
    return back("critical")


@app.route("/critical/action", methods=["POST"])
@module_required("critical")
def critical_action():
    db = get_db()
    critical_id = request.form.get("critical_id", type=int)
    action = request.form.get("action")
    note = request.form.get("handle_note", "").strip()
    row = db.execute("SELECT * FROM critical_values WHERE critical_id=?", (critical_id,)).fetchone()
    if not row:
        flash("危急值记录不存在", "error")
        return back("critical")
    role = session["user"]["role"]
    now = now_str()
    if action == "notify":
        if role not in ("admin", "qa", "nurse"):
            flash("当前角色无权执行通知操作", "error")
            return back("critical")
        if row["status"] != "待通知":
            flash("仅待通知状态可执行通知", "error")
            return back("critical")
        db.execute("UPDATE critical_values SET status='已通知', notify_time=? WHERE critical_id=?", (now, critical_id))
        log_action("危急值管理", "电话+系统双通道通知", critical_id, f"{row['item_name']} {row['result_value']}：待通知 → 已通知")
        msg = "已记录双通道通知时间，等待临床接收确认"
    elif action == "receive":
        if role not in ("admin", "doctor", "nurse"):
            flash("只有医生/护士（或管理员）可以接收危急值", "error")
            return back("critical")
        if row["status"] != "已通知":
            flash("仅已通知状态可执行接收确认", "error")
            return back("critical")
        db.execute("UPDATE critical_values SET status='已接收', receive_time=? WHERE critical_id=?", (now, critical_id))
        log_action("危急值管理", "临床接收确认", critical_id, f"{row['item_name']} {row['result_value']}：已通知 → 已接收")
        msg = "已确认接收危急值，请医生及时处置并反馈"
    elif action == "handle":
        if role not in ("admin", "doctor"):
            flash("只有医生（或管理员）可以处置危急值", "error")
            return back("critical")
        if row["status"] != "已接收":
            flash("仅已接收状态可填写处置并反馈", "error")
            return back("critical")
        db.execute("UPDATE critical_values SET status='已反馈', handle_time=?, handle_note=? WHERE critical_id=?",
                   (now, note or "已按危急值流程处置并复查", critical_id))
        log_action("危急值管理", "危急值处置反馈闭环", critical_id,
                   f"{row['item_name']} {row['result_value']}：已接收 → 已反馈，处置：{note or '已按危急值流程处置并复查'}")
        msg = "危急值处置已反馈，流程闭环完成"
    else:
        flash("未知操作", "error")
        return back("critical")
    db.commit()
    flash(msg, "success")
    return back("critical")


# --------------------------------------------------------------------------
# 费用、结算、出院与随访
# --------------------------------------------------------------------------
def fetch_active_billing(db):
    rows = db.execute(
        """SELECT a.*, p.name patient_name, p.insurance_type, w.ward_name, b.room_no, b.bed_no,
                  s.name doctor_name,
                  (SELECT COALESCE(SUM(amount),0) FROM fee_details f
                    WHERE f.admission_id=a.admission_id AND f.status='已计费') AS bill_total,
                  (SELECT COUNT(*) FROM fee_details f WHERE f.admission_id=a.admission_id AND f.status='已计费') AS fee_count
           FROM admissions a JOIN patients p ON p.patient_id=a.patient_id
           JOIN wards w ON w.ward_id=a.ward_id LEFT JOIN beds b ON b.bed_id=a.bed_id
           LEFT JOIN staff s ON s.staff_id=a.doctor_id
           WHERE a.patient_status IN ('在院','待出院') ORDER BY a.admission_time DESC"""
    ).fetchall()
    settled = {}
    for r in db.execute(
        "SELECT * FROM settlements WHERE status='已结算' ORDER BY settlement_id DESC"
    ).fetchall():
        settled.setdefault(r["admission_id"], r)
    result = []
    for r in rows:
        d = dict(r)
        d["settlement"] = settled.get(r["admission_id"])
        d["settled"] = d["settlement"] is not None
        result.append(d)
    return result


@app.route("/fees")
@module_required("fees")
def fees():
    db = get_db()
    billing = fetch_active_billing(db)
    fee_rows = db.execute(
        """SELECT f.*, p.name patient_name, a.admission_no
           FROM fee_details f JOIN admissions a ON a.admission_id=f.admission_id
           JOIN patients p ON p.patient_id=a.patient_id
           ORDER BY f.charge_time DESC, f.fee_id DESC LIMIT 40"""
    ).fetchall()
    settlements = db.execute(
        """SELECT st.*, p.name patient_name, a.admission_no
           FROM settlements st JOIN admissions a ON a.admission_id=st.admission_id
           JOIN patients p ON p.patient_id=a.patient_id ORDER BY st.settlement_time DESC LIMIT 20"""
    ).fetchall()
    discharges = db.execute(
        """SELECT d.*, a.admission_no, p.name patient_name, w.ward_name, b.room_no, b.bed_no,
                  f.followup_id, f.plan_time, f.status followup_status, f.method followup_method, f.content followup_content
           FROM discharge_records d JOIN admissions a ON a.admission_id=d.admission_id
           JOIN patients p ON p.patient_id=a.patient_id JOIN wards w ON w.ward_id=a.ward_id
           LEFT JOIN beds b ON b.bed_id=a.bed_id
           LEFT JOIN followup_records f ON f.discharge_id=d.discharge_id
           ORDER BY d.discharge_time DESC LIMIT 10"""
    ).fetchall()
    total_prepay = sum(a["prepay_balance"] for a in billing)
    total_bills = sum(a["bill_total"] for a in billing)
    alerts = [a for a in billing if a["prepay_balance"] < 1000]
    return render_template(
        "fees.html", billing=billing, fee_rows=fee_rows, settlements=settlements,
        discharges=discharges, total_prepay=total_prepay, total_bills=total_bills,
        alerts=alerts, role=session["user"]["role"],
    )


@app.route("/fees/prepay", methods=["POST"])
@module_required("fees")
def fee_prepay():
    if not ensure_role("admin", "cashier"):
        return back("fees")
    db = get_db()
    admission_id = request.form.get("admission_id", type=int)
    try:
        amount = float(request.form.get("amount", "0") or 0)
    except ValueError:
        amount = 0
    if amount <= 0:
        flash("充值金额必须大于 0", "error")
        return back("fees")
    admission = db.execute("SELECT * FROM admissions WHERE admission_id=? AND patient_status IN ('在院','待出院')",
                           (admission_id,)).fetchone()
    if not admission:
        flash("住院记录不存在或已出院", "error")
        return back("fees")
    db.execute(
        "INSERT INTO prepay_records(admission_id, prepay_no, amount, pay_method, pay_time, cashier_id, remark) VALUES (?,?,?,?,?,?,?)",
        (admission_id, gen_no("PP"), amount, request.form.get("pay_method", "银行卡"), now_str(), staff_id(), "住院期间补交预交金"),
    )
    db.execute("UPDATE admissions SET prepay_balance = prepay_balance + ? WHERE admission_id=?", (amount, admission_id))
    log_action("费用管理", "预交金充值", admission_id,
               f"住院 {admission['admission_no']} 补交预交金 {amount:.2f} 元，方式：{request.form.get('pay_method', '银行卡')}")
    db.commit()
    flash(f"预交金充值成功：{amount:.2f} 元", "success")
    return back("fees")


@app.route("/fees/settle", methods=["POST"])
@module_required("fees")
def fee_settle():
    if not ensure_role("admin", "cashier"):
        return back("fees")
    db = get_db()
    admission_id = request.form.get("admission_id", type=int)
    admission = db.execute(
        "SELECT * FROM admissions WHERE admission_id=? AND patient_status IN ('在院','待出院')",
        (admission_id,),
    ).fetchone()
    if not admission:
        flash("住院记录不存在或已出院", "error")
        return back("fees")
    existing = db.execute(
        "SELECT settlement_no FROM settlements WHERE admission_id=? AND status='已结算'", (admission_id,)
    ).fetchone()
    if existing:
        flash(f"该患者已完成出院结算（{existing['settlement_no']}），无需重复结算", "warning")
        return back("fees")
    total = db.execute(
        "SELECT COALESCE(SUM(amount),0) FROM fee_details WHERE admission_id=? AND status='已计费'", (admission_id,)
    ).fetchone()[0]
    total = round(total, 2)
    if total <= 0:
        flash("当前患者暂无可结算费用", "error")
        return back("fees")
    balance = round(admission["prepay_balance"], 2)
    insurance_paid = round(total * 0.7, 2) if admission["insurance_flag"] else 0.0
    self_paid = round(total - insurance_paid, 2)
    prepay_used = round(min(balance, self_paid), 2)
    refund = round(max(0.0, balance - self_paid), 2) if balance > self_paid else 0.0
    supplement = round(max(0.0, self_paid - balance), 2)
    settlement_no = gen_no("ST")
    db.execute(
        """INSERT INTO settlements(admission_id, settlement_no, total_amount, insurance_paid, self_paid,
                                   prepay_used, refund_amount, supplement_amount, settlement_time, cashier_id, status)
           VALUES (?,?,?,?,?,?,?,?,?,?, '已结算')""",
        (admission_id, settlement_no, total, insurance_paid, self_paid, prepay_used, refund, supplement, now_str(), staff_id()),
    )
    db.execute("UPDATE admissions SET total_cost=?, prepay_balance=0, patient_status='待出院' WHERE admission_id=?",
               (total, admission_id))
    log_action("费用管理", "出院结算", admission_id,
               f"住院 {admission['admission_no']}：总费用 {total:.2f}，医保支付 {insurance_paid:.2f}，自付 {self_paid:.2f}，"
               f"预交金抵扣 {prepay_used:.2f}，应退 {refund:.2f}，应补 {supplement:.2f}，结算单 {settlement_no}")
    db.commit()
    flash(f"结算完成：总费用 {total:.2f} 元，医保支付 {insurance_paid:.2f} 元，自付 {self_paid:.2f} 元，"
          f"应退 {refund:.2f} 元，应补 {supplement:.2f} 元。患者已进入待出院状态。", "success")
    return back("fees")


@app.route("/fees/discharge", methods=["POST"])
@module_required("fees")
def fee_discharge():
    if not ensure_role("admin", "doctor", "nurse"):
        return back("fees")
    db = get_db()
    admission_id = request.form.get("admission_id", type=int)
    admission = db.execute(
        """SELECT a.*, p.name patient_name FROM admissions a JOIN patients p ON p.patient_id=a.patient_id
           WHERE a.admission_id=?""",
        (admission_id,),
    ).fetchone()
    if not admission or admission["patient_status"] not in ("在院", "待出院"):
        flash("住院记录不存在或已出院", "error")
        return back("fees")
    settled = db.execute(
        "SELECT * FROM settlements WHERE admission_id=? AND status='已结算' ORDER BY settlement_id DESC LIMIT 1",
        (admission_id,),
    ).fetchone()
    if not settled:
        flash("请先由收费员完成出院结算，再办理出院", "warning")
        return back("fees")
    if admission["patient_status"] != "待出院":
        flash("请先完成结算，使患者进入待出院状态后再办理出院", "warning")
        return back("fees")
    now = datetime.now()
    discharge_time = now.strftime("%Y-%m-%d %H:%M")
    plan_time = (now + timedelta(days=7)).strftime("%Y-%m-%d 10:00")
    cur = db.execute(
        """INSERT INTO discharge_records(admission_id, discharge_time, discharge_diagnosis, discharge_outcome,
                                         discharge_summary, discharge_medication, followup_plan, doctor_id)
           VALUES (?,?,?,?,?,?,?,?)""",
        (admission_id, discharge_time, admission["admission_diagnosis"] or "住院治疗后好转", "好转",
         "患者症状缓解，生命体征平稳，经评估达到出院标准，准予出院。",
         "按医嘱带药，详见出院带药清单；注意休息与复诊。",
         "出院后 1 周电话随访，4 周门诊复诊。", admission["doctor_id"] or staff_id()),
    )
    discharge_id = cur.lastrowid
    db.execute("UPDATE admissions SET patient_status='已出院', discharge_time=? WHERE admission_id=?",
               (discharge_time, admission_id))
    if admission["bed_id"]:
        db.execute("UPDATE beds SET status='待清洁', current_admission_id=NULL WHERE bed_id=?", (admission["bed_id"],))
    db.execute(
        "INSERT INTO followup_records(discharge_id, plan_time, method, content, status, created_at) VALUES (?,?,?,?, '待随访', ?)",
        (discharge_id, plan_time, "电话", "评估康复情况、用药依从性与复诊提醒", discharge_time),
    )
    log_action("出院管理", "办理出院并生成随访任务", admission_id,
               f"患者 {admission['patient_name']} 出院，诊断：{admission['admission_diagnosis'] or '住院治疗后好转'}；床位转待清洁；随访计划 {plan_time}")
    db.commit()
    flash(f"出院办理完成：{admission['patient_name']} 已出院，床位已转为待清洁，随访任务已生成", "success")
    return back("fees")


@app.route("/fees/followup", methods=["POST"])
@module_required("fees")
def followup_done():
    if not ensure_role("admin", "nurse", "qa"):
        return back("fees")
    db = get_db()
    followup_id = request.form.get("followup_id", type=int)
    row = db.execute("SELECT * FROM followup_records WHERE followup_id=?", (followup_id,)).fetchone()
    if not row:
        flash("随访记录不存在", "error")
        return back("fees")
    if row["status"] == "已完成":
        flash("该随访任务已完成", "warning")
        return back("fees")
    db.execute("UPDATE followup_records SET status='已完成' WHERE followup_id=?", (followup_id,))
    log_action("出院管理", "完成随访", followup_id, f"随访任务 {followup_id}：{row['status']} → 已完成")
    db.commit()
    flash("随访任务已标记完成", "success")
    return back("fees")


# --------------------------------------------------------------------------
# 审计日志与用户权限
# --------------------------------------------------------------------------
@app.route("/audit")
@module_required("audit")
def audit():
    db = get_db()
    module_filter = request.args.get("module", "").strip()
    sql = "SELECT * FROM audit_logs WHERE 1=1"
    params = []
    if module_filter:
        sql += " AND module=?"
        params.append(module_filter)
    sql += " ORDER BY log_id DESC LIMIT 150"
    logs = db.execute(sql, params).fetchall()
    modules = [r["module"] for r in db.execute("SELECT DISTINCT module FROM audit_logs ORDER BY module")]
    return render_template("audit.html", logs=logs, modules=modules, module_filter=module_filter)


@app.route("/users")
@module_required("users")
def users():
    db = get_db()
    rows = db.execute(
        """SELECT u.*, s.name staff_name, s.title staff_title, s.dept_id
           FROM users u LEFT JOIN staff s ON s.staff_id=u.staff_id ORDER BY u.user_id"""
    ).fetchall()
    staff = db.execute(
        "SELECT s.*, d.dept_name FROM staff s LEFT JOIN departments d ON d.dept_id=s.dept_id ORDER BY s.staff_id"
    ).fetchall()
    modules = [(m, label) for m, label, _, _ in NAV_ITEMS]
    matrix = {}
    for role in ROLE_LABELS:
        matrix[role] = {m: can_access(role, m) for m, _ in modules}
    return render_template("users.html", users=rows, staff=staff, modules=modules,
                           matrix=matrix, role_labels=ROLE_LABELS)


# --------------------------------------------------------------------------
# 错误处理与启动
# --------------------------------------------------------------------------
@app.errorhandler(404)
def not_found(_e):
    flash("页面不存在", "warning")
    return redirect(url_for("dashboard") if session.get("user") else url_for("login"))


if __name__ == "__main__":
    print("=" * 62)
    print("医院病房管理系统演示版已启动：http://127.0.0.1:5000")
    print("演示账号：admin/admin123、doctor/doctor123、nurse/nurse123")
    print("          cashier/cashier123、pharm/pharm123、qa/qa123")
    print("=" * 62)
    app.run(host="127.0.0.1", port=5000, debug=False)
