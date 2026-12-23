-- 医院病房管理系统演示版数据库结构（SQLite）
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS departments (
    dept_id INTEGER PRIMARY KEY AUTOINCREMENT,
    dept_name TEXT NOT NULL,
    dept_type TEXT NOT NULL DEFAULT '临床'
);

CREATE TABLE IF NOT EXISTS wards (
    ward_id INTEGER PRIMARY KEY AUTOINCREMENT,
    dept_id INTEGER NOT NULL,
    ward_name TEXT NOT NULL,
    bed_total INTEGER NOT NULL DEFAULT 0,
    FOREIGN KEY (dept_id) REFERENCES departments(dept_id)
);

CREATE TABLE IF NOT EXISTS beds (
    bed_id INTEGER PRIMARY KEY AUTOINCREMENT,
    ward_id INTEGER NOT NULL,
    room_no TEXT NOT NULL,
    bed_no TEXT NOT NULL,
    bed_type TEXT NOT NULL DEFAULT '普通',
    status TEXT NOT NULL DEFAULT '空闲',
    current_admission_id INTEGER,
    FOREIGN KEY (ward_id) REFERENCES wards(ward_id)
);

CREATE TABLE IF NOT EXISTS staff (
    staff_id INTEGER PRIMARY KEY AUTOINCREMENT,
    staff_no TEXT UNIQUE NOT NULL,
    name TEXT NOT NULL,
    role_type TEXT NOT NULL,
    title TEXT,
    dept_id INTEGER,
    FOREIGN KEY (dept_id) REFERENCES departments(dept_id)
);

CREATE TABLE IF NOT EXISTS users (
    user_id INTEGER PRIMARY KEY AUTOINCREMENT,
    username TEXT UNIQUE NOT NULL,
    password_hash TEXT NOT NULL,
    display_name TEXT NOT NULL,
    role TEXT NOT NULL,
    role_label TEXT NOT NULL,
    staff_id INTEGER,
    status TEXT NOT NULL DEFAULT '启用'
);

CREATE TABLE IF NOT EXISTS patients (
    patient_id INTEGER PRIMARY KEY AUTOINCREMENT,
    medical_record_no TEXT UNIQUE NOT NULL,
    name TEXT NOT NULL,
    gender TEXT NOT NULL,
    birth_date TEXT,
    id_no TEXT,
    phone TEXT,
    blood_type TEXT,
    allergy_history TEXT DEFAULT '',
    insurance_type TEXT NOT NULL DEFAULT '居民医保',
    status TEXT NOT NULL DEFAULT '正常',
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS admissions (
    admission_id INTEGER PRIMARY KEY AUTOINCREMENT,
    admission_no TEXT UNIQUE NOT NULL,
    patient_id INTEGER NOT NULL,
    dept_id INTEGER NOT NULL,
    ward_id INTEGER NOT NULL,
    bed_id INTEGER,
    doctor_id INTEGER,
    nurse_id INTEGER,
    admission_type TEXT NOT NULL DEFAULT '门诊',
    admission_diagnosis TEXT,
    admission_time TEXT NOT NULL,
    discharge_time TEXT,
    patient_status TEXT NOT NULL DEFAULT '在院',
    prepay_balance REAL NOT NULL DEFAULT 0,
    total_cost REAL NOT NULL DEFAULT 0,
    insurance_flag INTEGER NOT NULL DEFAULT 1,
    FOREIGN KEY (patient_id) REFERENCES patients(patient_id),
    FOREIGN KEY (dept_id) REFERENCES departments(dept_id),
    FOREIGN KEY (ward_id) REFERENCES wards(ward_id),
    FOREIGN KEY (bed_id) REFERENCES beds(bed_id)
);

CREATE TABLE IF NOT EXISTS orders (
    order_id INTEGER PRIMARY KEY AUTOINCREMENT,
    order_no TEXT UNIQUE NOT NULL,
    admission_id INTEGER NOT NULL,
    order_type TEXT NOT NULL DEFAULT '长期',
    order_category TEXT NOT NULL,
    order_content TEXT NOT NULL,
    doctor_id INTEGER,
    priority TEXT NOT NULL DEFAULT '常规',
    status TEXT NOT NULL DEFAULT '待审核',
    created_at TEXT NOT NULL,
    signed_at TEXT,
    verify_nurse_id INTEGER,
    reject_reason TEXT,
    stop_reason TEXT,
    executed_at TEXT,
    FOREIGN KEY (admission_id) REFERENCES admissions(admission_id)
);

CREATE TABLE IF NOT EXISTS nursing_assessments (
    assessment_id INTEGER PRIMARY KEY AUTOINCREMENT,
    admission_id INTEGER NOT NULL,
    assess_type TEXT NOT NULL,
    total_score REAL,
    risk_level TEXT NOT NULL,
    measures TEXT,
    assessor_id INTEGER,
    assess_time TEXT NOT NULL,
    FOREIGN KEY (admission_id) REFERENCES admissions(admission_id)
);

CREATE TABLE IF NOT EXISTS vital_signs (
    vital_id INTEGER PRIMARY KEY AUTOINCREMENT,
    admission_id INTEGER NOT NULL,
    record_time TEXT NOT NULL,
    temperature REAL,
    pulse INTEGER,
    respiration INTEGER,
    systolic_bp INTEGER,
    diastolic_bp INTEGER,
    spo2 REAL,
    recorder_id INTEGER,
    FOREIGN KEY (admission_id) REFERENCES admissions(admission_id)
);

CREATE TABLE IF NOT EXISTS critical_values (
    critical_id INTEGER PRIMARY KEY AUTOINCREMENT,
    admission_id INTEGER NOT NULL,
    item_name TEXT NOT NULL,
    result_value TEXT NOT NULL,
    reporter TEXT,
    found_time TEXT NOT NULL,
    notify_time TEXT,
    receive_time TEXT,
    handle_note TEXT,
    handle_time TEXT,
    status TEXT NOT NULL DEFAULT '待通知',
    FOREIGN KEY (admission_id) REFERENCES admissions(admission_id)
);

CREATE TABLE IF NOT EXISTS fee_details (
    fee_id INTEGER PRIMARY KEY AUTOINCREMENT,
    admission_id INTEGER NOT NULL,
    order_id INTEGER,
    fee_type TEXT NOT NULL,
    item_name TEXT NOT NULL,
    qty REAL NOT NULL DEFAULT 1,
    unit_price REAL NOT NULL DEFAULT 0,
    amount REAL NOT NULL DEFAULT 0,
    charge_time TEXT NOT NULL,
    operator_id INTEGER,
    status TEXT NOT NULL DEFAULT '已计费',
    FOREIGN KEY (admission_id) REFERENCES admissions(admission_id)
);

CREATE TABLE IF NOT EXISTS prepay_records (
    prepay_id INTEGER PRIMARY KEY AUTOINCREMENT,
    admission_id INTEGER NOT NULL,
    prepay_no TEXT NOT NULL,
    amount REAL NOT NULL,
    pay_method TEXT NOT NULL DEFAULT '银行卡',
    pay_time TEXT NOT NULL,
    cashier_id INTEGER,
    remark TEXT,
    FOREIGN KEY (admission_id) REFERENCES admissions(admission_id)
);

CREATE TABLE IF NOT EXISTS settlements (
    settlement_id INTEGER PRIMARY KEY AUTOINCREMENT,
    admission_id INTEGER NOT NULL,
    settlement_no TEXT NOT NULL,
    total_amount REAL NOT NULL,
    insurance_paid REAL NOT NULL DEFAULT 0,
    self_paid REAL NOT NULL DEFAULT 0,
    prepay_used REAL NOT NULL DEFAULT 0,
    refund_amount REAL NOT NULL DEFAULT 0,
    supplement_amount REAL NOT NULL DEFAULT 0,
    settlement_time TEXT NOT NULL,
    cashier_id INTEGER,
    status TEXT NOT NULL DEFAULT '已结算',
    FOREIGN KEY (admission_id) REFERENCES admissions(admission_id)
);

CREATE TABLE IF NOT EXISTS discharge_records (
    discharge_id INTEGER PRIMARY KEY AUTOINCREMENT,
    admission_id INTEGER NOT NULL,
    discharge_time TEXT NOT NULL,
    discharge_diagnosis TEXT,
    discharge_outcome TEXT NOT NULL DEFAULT '好转',
    discharge_summary TEXT,
    discharge_medication TEXT,
    followup_plan TEXT,
    doctor_id INTEGER,
    FOREIGN KEY (admission_id) REFERENCES admissions(admission_id)
);

CREATE TABLE IF NOT EXISTS followup_records (
    followup_id INTEGER PRIMARY KEY AUTOINCREMENT,
    discharge_id INTEGER NOT NULL,
    plan_time TEXT NOT NULL,
    method TEXT DEFAULT '电话',
    content TEXT,
    status TEXT NOT NULL DEFAULT '待随访',
    created_at TEXT NOT NULL,
    FOREIGN KEY (discharge_id) REFERENCES discharge_records(discharge_id)
);

CREATE TABLE IF NOT EXISTS audit_logs (
    log_id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER,
    username TEXT,
    role_label TEXT,
    module TEXT NOT NULL,
    action TEXT NOT NULL,
    biz_id TEXT,
    detail TEXT,
    ip TEXT,
    created_at TEXT NOT NULL
);
