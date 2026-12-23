# -*- coding: utf-8 -*-
"""数据库连接、初始化、演示数据与通用工具。"""
import os
import random
import sqlite3
from datetime import datetime, timedelta
from pathlib import Path

from flask import g, session
from werkzeug.security import generate_password_hash

BASE_DIR = Path(__file__).resolve().parent
DB_PATH = BASE_DIR / "hospital.db"
SCHEMA_PATH = BASE_DIR / "schema.sql"

ROLE_LABELS = {
    "admin": "系统管理员",
    "doctor": "住院医生",
    "nurse": "病区护士",
    "cashier": "住院收费员",
    "pharmacist": "药房药师",
    "qa": "医务科质控",
}

# 每个角色可访问的模块
ROLE_PERMS = {
    "admin": {"dashboard", "patients", "beds", "orders", "nursing", "critical", "fees", "audit", "users"},
    "doctor": {"dashboard", "patients", "beds", "orders", "nursing", "critical", "fees"},
    "nurse": {"dashboard", "patients", "beds", "orders", "nursing", "critical", "fees"},
    "cashier": {"dashboard", "patients", "beds", "fees"},
    "pharmacist": {"dashboard", "patients", "orders"},
    "qa": {"dashboard", "patients", "beds", "orders", "nursing", "critical", "fees", "audit"},
}

NAV_ITEMS = [
    ("dashboard", "工作台", "/dashboard", "台"),
    ("patients", "患者与住院", "/patients", "患"),
    ("beds", "床位管理", "/beds", "床"),
    ("orders", "医嘱管理", "/orders", "嘱"),
    ("nursing", "护理评估", "/nursing", "护"),
    ("critical", "危急值闭环", "/critical", "危"),
    ("fees", "费用与出院", "/fees", "费"),
    ("audit", "审计日志", "/audit", "审"),
    ("users", "用户与权限", "/users", "管"),
]

DEMO_USERS = [
    ("admin", "admin123", "系统管理员", "admin", 7),
    ("doctor", "doctor123", "张伟 医生", "doctor", 1),
    ("nurse", "nurse123", "李娜 护士", "nurse", 3),
    ("cashier", "cashier123", "王芳 收费员", "cashier", 5),
    ("pharm", "pharm123", "刘洋 药师", "pharmacist", 4),
    ("qa", "qa123", "陈静 质控", "qa", 6),
]


def now_str(dt=None):
    return (dt or datetime.now()).strftime("%Y-%m-%d %H:%M")


def today_str():
    return datetime.now().strftime("%Y-%m-%d")


def gen_no(prefix):
    return f"{prefix}{datetime.now().strftime('%y%m%d%H%M%S')}{random.randint(10, 99)}"


def get_db():
    if "db" not in g:
        g.db = sqlite3.connect(DB_PATH)
        g.db.row_factory = sqlite3.Row
        g.db.execute("PRAGMA foreign_keys = ON")
    return g.db


def close_db(exc=None):
    db = g.pop("db", None)
    if db is not None:
        db.close()


def can_access(role, module):
    return module in ROLE_PERMS.get(role, set())


def log_action(module, action, biz_id="", detail="", db=None):
    """写入审计日志；可在事务中使用传入的 db。"""
    from flask import has_request_context, request
    if db is None:
        db = get_db()
    user = session.get("user") if has_request_context() else None
    ip = request.remote_addr if has_request_context() else "system"
    db.execute(
        "INSERT INTO audit_logs(user_id, username, role_label, module, action, biz_id, detail, ip, created_at) "
        "VALUES (?,?,?,?,?,?,?,?,?)",
        (
            user.get("user_id") if user else None,
            user.get("username") if user else "system",
            user.get("role_label") if user else "系统",
            module, action, str(biz_id or ""), detail or "", ip or "", now_str(),
        ),
    )


def init_db(seed=True):
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.executescript(SCHEMA_PATH.read_text(encoding="utf-8"))
    conn.commit()
    count = conn.execute("SELECT COUNT(*) FROM users").fetchone()[0]
    if count == 0 and seed:
        seed_db(conn)
    conn.close()


def seed_db(conn):
    now = datetime.now()
    today = now.strftime("%Y-%m-%d")

    # --- 组织与人员 -------------------------------------------------------
    conn.executemany(
        "INSERT INTO departments(dept_name, dept_type) VALUES (?,?)",
        [("心血管内科", "临床"), ("普外科", "临床"), ("重症医学科", "临床")],
    )
    conn.executemany(
        "INSERT INTO wards(dept_id, ward_name, bed_total) VALUES (?,?,?)",
        [(1, "内一病区", 6), (2, "外科病区", 6), (3, "监护病区", 4)],
    )
    staff = [
        ("D001", "张伟", "医生", "副主任医师", 1),
        ("D002", "陈明", "医生", "主治医师", 2),
        ("N001", "李娜", "护士", "主管护师", 1),
        ("P001", "刘洋", "药师", "主管药师", 1),
        ("C001", "王芳", "收费员", "住院收费员", 1),
        ("Q001", "陈静", "质控", "医务科副科长", 1),
        ("A001", "管理员", "管理员", "系统管理员", 1),
    ]
    conn.executemany(
        "INSERT INTO staff(staff_no, name, role_type, title, dept_id) VALUES (?,?,?,?,?)", staff
    )
    for username, pwd, display, role, staff_id in DEMO_USERS:
        conn.execute(
            "INSERT INTO users(username, password_hash, display_name, role, role_label, staff_id, status) "
            "VALUES (?,?,?,?,?,?, '启用')",
            (username, generate_password_hash(pwd), display, role, ROLE_LABELS[role], staff_id),
        )

    # --- 床位 -------------------------------------------------------------
    bed_rows = []
    # ward 1: 301 / 302
    for room, nos in [("301", ["01", "02", "03"]), ("302", ["01", "02", "03"])]:
        for bn in nos:
            bed_rows.append((1, room, bn))
    for room, nos in [("303", ["01", "02", "03"]), ("304", ["01", "02", "03"])]:
        for bn in nos:
            bed_rows.append((2, room, bn))
    for room, nos in [("401", ["01", "02"]), ("402", ["01", "02"])]:
        for bn in nos:
            bed_rows.append((3, room, bn))
    conn.executemany(
        "INSERT INTO beds(ward_id, room_no, bed_no, bed_type, status) VALUES (?,?,?,?,?)",
        [(w, r, b, "监护" if w == 3 else "普通", "空闲") for w, r, b in bed_rows],
    )
    # 初始状态：1/2/7/13 占用，5/10 待清洁，6 维修，12 停用
    for bid, st in [(1, "占用"), (2, "占用"), (7, "占用"), (13, "占用"),
                    (5, "待清洁"), (10, "待清洁"), (6, "维修"), (12, "停用")]:
        conn.execute("UPDATE beds SET status=? WHERE bed_id=?", (st, bid))

    # --- 患者 -------------------------------------------------------------
    patients = [
        ("MR20260001", "王建国", "男", "1955-03-12", "110101195503120011", "13800001001", "A", "青霉素", "职工医保"),
        ("MR20260002", "李秀兰", "女", "1962-07-08", "110101196207080022", "13800001002", "B", "磺胺类", "居民医保"),
        ("MR20260003", "赵强", "男", "1988-11-22", "110101198811220033", "13800001003", "O", "无", "职工医保"),
        ("MR20260004", "陈晓梅", "女", "1949-01-30", "110101194901300044", "13800001004", "A", "无", "居民医保"),
        ("MR20260005", "刘志明", "男", "1958-09-17", "110101195809170055", "13800001005", "B", "海鲜", "职工医保"),
    ]
    conn.executemany(
        "INSERT INTO patients(medical_record_no, name, gender, birth_date, id_no, phone, blood_type, allergy_history, insurance_type, status, created_at) "
        "VALUES (?,?,?,?,?,?,?,?,?, '正常', ?)",
        [p + (now_str(),) for p in patients],
    )

    # --- 在院住院登记 ------------------------------------------------------
    admissions = [
        ("ADM2026122001", 1, 1, 1, 1, 1, 3, "门诊", "冠心病 不稳定型心绞痛", "2026-12-20 09:30", "在院", 5000, 540, 1),
        ("ADM2026122101", 2, 1, 1, 2, 1, 3, "门诊", "2型糖尿病 血糖控制不佳", "2026-12-21 10:15", "在院", 3000, 360, 1),
        ("ADM2026122201", 3, 2, 2, 7, 2, 3, "急诊", "急性阑尾炎术后", "2026-12-22 14:20", "在院", 6000, 1360, 1),
        ("ADM2026121901", 4, 3, 3, 13, 1, 3, "急诊", "重症肺炎 呼吸衰竭", "2026-12-19 20:05", "在院", 8000, 1260.15, 1),
        ("ADM2026121501", 5, 1, 1, 5, 1, 3, "门诊", "慢阻肺急性加重", "2026-12-15 09:10", "已出院", 0, 3680, 1),
    ]
    for a in admissions:
        conn.execute(
            "INSERT INTO admissions(admission_no, patient_id, dept_id, ward_id, bed_id, doctor_id, nurse_id, admission_type, admission_diagnosis, admission_time, patient_status, prepay_balance, total_cost, insurance_flag) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            a,
        )
    conn.execute("UPDATE admissions SET discharge_time='2026-12-22 10:30' WHERE admission_id=5")
    for bid, aid in [(1, 1), (2, 2), (7, 3), (13, 4)]:
        conn.execute("UPDATE beds SET current_admission_id=? WHERE bed_id=?", (aid, bid))
    conn.execute("UPDATE beds SET current_admission_id=NULL, status='待清洁' WHERE bed_id=5")

    # --- 预交金与费用 ------------------------------------------------------
    prepays = [
        (1, "PP2026122001", 5000, "银行卡", "2026-12-20 09:20", 5, "入院预交金"),
        (2, "PP2026122101", 3000, "微信", "2026-12-21 10:05", 5, "入院预交金"),
        (3, "PP2026122201", 6000, "银行卡", "2026-12-22 14:10", 5, "急诊入院预交金"),
        (4, "PP2026121901", 8000, "银行卡", "2026-12-19 19:55", 5, "急诊预交金"),
        (5, "PP2026121501", 2000, "现金", "2026-12-15 09:00", 5, "入院预交金"),
    ]
    conn.executemany(
        "INSERT INTO prepay_records(admission_id, prepay_no, amount, pay_method, pay_time, cashier_id, remark) VALUES (?,?,?,?,?,?,?)",
        prepays,
    )
    fees = [
        (1, None, "床位", "床位费（3日）", 3, 180, 540, "2026-12-22 08:00", 5, "已计费"),
        (2, None, "床位", "床位费（2日）", 2, 180, 360, "2026-12-22 08:00", 5, "已计费"),
        (3, None, "手术", "阑尾切除术", 1, 800, 800, "2026-12-22 16:00", 5, "已计费"),
        (3, None, "床位", "床位费（2日）", 2, 180, 360, "2026-12-22 08:00", 5, "已计费"),
        (3, None, "药品", "注射用头孢呋辛钠", 4, 50, 200, "2026-12-22 17:00", 4, "已计费"),
        (4, None, "床位", "监护床位费（3日）", 3, 300, 900, "2026-12-22 08:00", 5, "已计费"),
        (4, None, "治疗", "重症监护治疗", 1, 120, 120, "2026-12-22 08:30", 3, "已计费"),
        (4, 5, "药品", "注射用头孢哌酮钠舒巴坦钠", 1, 240.15, 240.15, "2026-12-23 08:30", 3, "已计费"),
        (5, None, "床位", "床位费（3日）", 3, 180, 540, "2026-12-18 08:00", 5, "已计费"),
        (5, None, "药品", "吸入用异丙托溴铵溶液", 4, 110, 440, "2026-12-18 10:00", 4, "已计费"),
        (5, None, "检查", "胸部CT平扫", 1, 2700, 2700, "2026-12-16 11:00", 5, "已计费"),
    ]
    conn.executemany(
        "INSERT INTO fee_details(admission_id, order_id, fee_type, item_name, qty, unit_price, amount, charge_time, operator_id, status) "
        "VALUES (?,?,?,?,?,?,?,?,?,?)",
        fees,
    )
    conn.execute(
        "INSERT INTO settlements(admission_id, settlement_no, total_amount, insurance_paid, self_paid, prepay_used, refund_amount, supplement_amount, settlement_time, cashier_id, status) "
        "VALUES (5, 'ST2026122201', 3680, 2576, 1104, 1104, 896, 0, '2026-12-22 10:10', 5, '已结算')"
    )

    # --- 医嘱 -------------------------------------------------------------
    orders = [
        ("ORD2026122301", 1, "长期", "药品", "阿司匹林肠溶片 100mg 口服 qd", 1, "常规", "待执行", "2026-12-23 08:10", "2026-12-23 08:12", 3, None, None, None),
        ("ORD2026122302", 1, "临时", "检验", "心肌酶谱复查", 1, "常规", "待审核", "2026-12-23 08:20", "2026-12-23 08:21", None, None, None, None),
        ("ORD2026122303", 2, "长期", "药品", "二甲双胍缓释片 0.5g 口服 bid", 1, "常规", "待校对", "2026-12-23 08:30", "2026-12-23 08:31", None, None, None, None),
        ("ORD2026122304", 3, "临时", "治疗", "切口换药 qd", 2, "常规", "待执行", "2026-12-23 08:40", "2026-12-23 08:41", 3, None, None, None),
        ("ORD2026122305", 4, "长期", "药品", "注射用头孢哌酮钠舒巴坦钠 3g ivgtt q8h", 1, "紧急", "已完成", "2026-12-23 07:50", "2026-12-23 07:52", 3, None, None, "2026-12-23 08:30"),
        ("ORD2026122306", 2, "临时", "检查", "糖化血红蛋白测定", 1, "常规", "已驳回", "2026-12-22 15:10", "2026-12-22 15:12", None, "建议补充近期血糖谱后重新开立", None, None),
    ]
    conn.executemany(
        "INSERT INTO orders(order_no, admission_id, order_type, order_category, order_content, doctor_id, priority, status, created_at, signed_at, verify_nurse_id, reject_reason, stop_reason, executed_at) "
        "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        orders,
    )

    # --- 护理评估、生命体征 ------------------------------------------------
    conn.executemany(
        "INSERT INTO nursing_assessments(admission_id, assess_type, total_score, risk_level, measures, assessor_id, assess_time) VALUES (?,?,?,?,?,?,?)",
        [
            (1, "入院评估", 85, "低风险", "一级护理，监测血压、心率，低盐低脂饮食", 3, "2026-12-20 10:10"),
            (2, "跌倒 Morse 评估", 55, "中风险", "床旁警示标识、夜间床栏、协助生活护理、监测血糖", 3, "2026-12-21 11:00"),
            (4, "压疮 Braden 评估", 12, "高风险", "气垫床、每 2 小时翻身、皮肤护理、加强营养支持", 3, "2026-12-19 21:30"),
            (5, "出院评估", 80, "低风险", "出院宣教、吸入剂使用指导、1 周后电话随访", 3, "2026-12-22 09:30"),
        ],
    )
    conn.executemany(
        "INSERT INTO vital_signs(admission_id, record_time, temperature, pulse, respiration, systolic_bp, diastolic_bp, spo2, recorder_id) VALUES (?,?,?,?,?,?,?,?,?)",
        [
            (1, "2026-12-23 07:30", 36.6, 78, 18, 138, 86, 97, 3),
            (2, "2026-12-23 07:35", 36.8, 82, 18, 132, 80, 98, 3),
            (4, "2026-12-23 07:40", 38.5, 108, 24, 96, 60, 91, 3),
        ],
    )

    # --- 危急值 -----------------------------------------------------------
    conn.executemany(
        "INSERT INTO critical_values(admission_id, item_name, result_value, reporter, found_time, notify_time, receive_time, handle_note, handle_time, status) VALUES (?,?,?,?,?,?,?,?,?,?)",
        [
            (4, "血钾", "6.2 mmol/L", "检验科 LIS", "2026-12-23 07:50", "2026-12-23 07:55", None, None, None, "已通知"),
            (2, "血糖", "28.6 mmol/L", "检验科 LIS", "2026-12-23 08:20", None, None, None, None, "待通知"),
        ],
    )

    # --- 出院与随访 --------------------------------------------------------
    conn.execute(
        "INSERT INTO discharge_records(admission_id, discharge_time, discharge_diagnosis, discharge_outcome, discharge_summary, discharge_medication, followup_plan, doctor_id) "
        "VALUES (5, '2026-12-22 10:30', '慢性阻塞性肺疾病急性加重', '好转', '患者咳嗽、气促明显缓解，体温正常，生命体征平稳，准予出院。', '噻托溴铵吸入粉雾剂 18μg 吸入 qd；布地奈德福莫特罗吸入剂 1 吸 bid', '出院后 1 周电话随访，4 周门诊复诊', 1)"
    )
    conn.execute(
        "INSERT INTO followup_records(discharge_id, plan_time, method, content, status, created_at) VALUES (1, '2026-12-29 10:00', '电话', '评估咳嗽气促、吸入剂使用及用药依从性，提醒复诊', '待随访', ?)",
        (now_str(),),
    )

    # --- 初始审计日志 ------------------------------------------------------
    conn.execute(
        "INSERT INTO audit_logs(user_id, username, role_label, module, action, biz_id, detail, ip, created_at) VALUES (1,'admin','系统管理员','系统','初始化演示数据','-','创建角色、床位、患者、医嘱及费用演示数据','127.0.0.1',?)",
        (now_str(),),
    )
    conn.commit()
