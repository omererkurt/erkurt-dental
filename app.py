from datetime import datetime, date
from flask import Flask, request, jsonify
from flask_sqlalchemy import SQLAlchemy
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from sqlalchemy import func
from datetime import timedelta

import os

app = Flask(__name__)

# SQLite veritabanı (aynı klasörde dosya olarak tutulur)
import os

BASE_DIR = os.path.abspath(os.path.dirname(__file__))
DB_PATH = os.path.join(BASE_DIR, "protez_takip.db")
app.config["SQLALCHEMY_DATABASE_URI"] = "sqlite:///" + DB_PATH

app.config["SQLALCHEMY_TRACK_MODIFICATIONS"] = False

db = SQLAlchemy(app)

# Sabit aşamalar
STAGES = ["tasarim", "uretim", "kontrol", "teslim"]

# Sabit iş türleri
JOB_TYPES = [
    "Zirkon altyapı",
    "Monolitik zirkon",
    "Metal altyapı",
    "Emax",
    "Dijital model",
]

# ------------------------
# Finans & Klinik Modelleri
# ------------------------
class Clinic(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(120), unique=True, nullable=False)

    def to_dict(self):
        return {"id": self.id, "name": self.name}


class ClinicPrice(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    clinic_id = db.Column(db.Integer, db.ForeignKey("clinic.id"), nullable=False)
    job_type = db.Column(db.String(80), nullable=False)
    unit_price = db.Column(db.Float, nullable=False)

    clinic = db.relationship("Clinic", backref=db.backref("prices", lazy=True))


class Payment(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    clinic_id = db.Column(db.Integer, db.ForeignKey("clinic.id"), nullable=False)
    amount = db.Column(db.Float, nullable=False)
    note = db.Column(db.String(200))
    created_at = db.Column(db.DateTime, default=datetime.utcnow)

    clinic = db.relationship("Clinic", backref=db.backref("payments", lazy=True))


# ------------------------
# İş Modeli
# ------------------------
class Job(db.Model):
    id = db.Column(db.Integer, primary_key=True)

    # Eski: defter mantığı için serbest klinik yazısı (şimdilik duruyor)
    clinic = db.Column(db.String(120), nullable=False)

    # Yeni: Klinik tablosuna bağlanmak için (şimdilik opsiyonel)
    clinic_id = db.Column(db.Integer, db.ForeignKey("clinic.id"))
    clinic_ref = db.relationship("Clinic")

    job_type = db.Column(db.String(80), nullable=False)
    qty = db.Column(db.Integer, nullable=False, default=1)
    due_date = db.Column(db.Date, nullable=False)
    note = db.Column(db.Text, nullable=True)
    stage = db.Column(db.String(20), nullable=False, default="tasarim")

    # Yeni: işin toplam ücreti (şimdilik 0 kalabilir, ileride otomatik hesaplayacağız)
    total_price = db.Column(db.Float, default=0)

    created_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow)

    def to_dict(self):
        today = date.today()
        is_overdue = self.due_date < today and self.stage != "teslim"
        is_due_today = self.due_date == today and self.stage != "teslim"

        return {
            "id": self.id,
            "clinic": self.clinic,
            "clinic_id": self.clinic_id,
            "job_type": self.job_type,
            "qty": self.qty,
            "due_date": self.due_date.isoformat(),
            "note": self.note or "",
            "stage": self.stage,
            "total_price": float(self.total_price or 0),
            "created_at": self.created_at.isoformat(),
            "is_overdue": is_overdue,
            "is_due_today": is_due_today,
        }

class ArchivedJob(db.Model):
    id = db.Column(db.Integer, primary_key=True)

    original_job_id = db.Column(db.Integer, nullable=True)

    clinic_id = db.Column(db.Integer, nullable=True)
    clinic_name = db.Column(db.String(120), nullable=False)

    job_type = db.Column(db.String(80), nullable=False)
    qty = db.Column(db.Integer, nullable=False, default=1)
    due_date = db.Column(db.Date, nullable=False)
    note = db.Column(db.Text, nullable=True)

    stage = db.Column(db.String(20), nullable=False)
    total_price = db.Column(db.Float, default=0)

    created_at = db.Column(db.DateTime, nullable=False)
    archived_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow)
    archived_reason = db.Column(db.String(120), nullable=False, default="silindi")

    def to_dict(self):
        return {
            "id": self.id,
            "original_job_id": self.original_job_id,
            "clinic_name": self.clinic_name,
            "job_type": self.job_type,
            "qty": self.qty,
            "due_date": self.due_date.isoformat(),
            "note": self.note or "",
            "stage": self.stage,
            "total_price": float(self.total_price or 0),
            "created_at": self.created_at.isoformat(),
            "archived_at": self.archived_at.isoformat(),
            "archived_reason": self.archived_reason,
        }

# ------------------------
# API
# ------------------------
@app.route("/api/meta", methods=["GET"])
def meta():
    return jsonify({"stages": STAGES, "job_types": JOB_TYPES})


@app.route("/api/jobs", methods=["GET"])
def list_jobs():
    jobs = Job.query.order_by(Job.created_at.desc()).all()
    return jsonify([j.to_dict() for j in jobs])


from reportlab.lib.pagesizes import A4
from reportlab.pdfgen import canvas
from reportlab.lib.units import mm
from flask import send_file
import io
from datetime import datetime

@app.route("/history/pdf", methods=["GET"])
def history_pdf():
    clinic = (request.args.get("clinic") or "").strip()
    date_from = (request.args.get("from") or "").strip()
    date_to = (request.args.get("to") or "").strip()

    if not clinic:
        return jsonify({"error": "clinic param gerekli"}), 400

    clinic_norm = clinic.strip().lower()
    q = ArchivedJob.query.filter(
        func.lower(func.trim(ArchivedJob.clinic_name)) == clinic_norm
    )


    # tarih filtreleri (opsiyonel)
    def parse_dt(s):
        if not s:
            return None
        try:
            return datetime.fromisoformat(s)
        except Exception:
            return None

    df = parse_dt(date_from)
    dt = parse_dt(date_to)

    if df:
        q = q.filter(ArchivedJob.archived_at >= df)

    if dt:
        q = q.filter(ArchivedJob.archived_at < (dt + timedelta(days=1)))


    items = q.order_by(ArchivedJob.archived_at.desc()).all()

    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=A4)
    # Türkçe karakterler için Windows Arial fontu
    font_path = r"C:\Windows\Fonts\arial.ttf"

    if os.path.exists(font_path):
        pdfmetrics.registerFont(TTFont("ArialTR", font_path))
        base_font = "ArialTR"
    else:
        base_font = "Helvetica"


    w, h = A4

    y = h - 18*mm
    c.setFont(base_font, 14)
    c.drawString(18*mm, y, f"ERKURT DENTAL - Geçmiş İşler")
    y -= 8*mm
    c.setFont(base_font, 11)
    c.drawString(18*mm, y, f"Müşteri: {clinic}")
    y -= 6*mm
    c.setFont(base_font, 9)
    c.drawString(18*mm, y, f"Filtre: {date_from or '-'}  →  {date_to or '-'}")
    y -= 10*mm

    # başlık
    c.setFont(base_font, 9)
    c.drawString(18*mm, y, "Tarih")
    c.drawString(50*mm, y, "İş Türü")
    c.drawRightString(150*mm, y, "Adet")
    c.drawRightString(190*mm, y, "Tutar")
    y -= 5*mm
    c.setLineWidth(0.5)
    c.line(18*mm, y, 195*mm, y)
    y -= 6*mm

    c.setFont(base_font, 9)
    total = 0.0
    for a in items:
        if y < 18*mm:
            c.showPage()
            y = h - 18*mm
            c.setFont(base_font, 9)
            c.drawString(18*mm, y, "Tarih")
            c.drawString(50*mm, y, "İş Türü")
            c.drawRightString(150*mm, y, "Adet")
            c.drawRightString(190*mm, y, "Tutar")
            y -= 5*mm
            c.line(18*mm, y, 195*mm, y)
            y -= 6*mm
            c.setFont(base_font, 9)

        tarih = (a.archived_at.strftime("%Y-%m-%d") if a.archived_at else "")
        tutar = float(a.total_price or 0)
        total += tutar

        c.drawString(18*mm, y, tarih)
        c.drawString(50*mm, y, (a.job_type or "")[:40])
        c.drawRightString(150*mm, y, str(a.qty))
        c.drawRightString(190*mm, y, f"{tutar:.2f}")
        y -= 6*mm

    y -= 2*mm
    c.setLineWidth(0.5)
    c.line(18*mm, y, 195*mm, y)
    y -= 8*mm
    c.setFont(base_font, 10)
    c.drawRightString(190*mm, y, f"Toplam: {total:.2f}")

    c.save()
    buf.seek(0)

    filename = f"gecmis_{clinic.replace(' ','_')}.pdf"
    return send_file(buf, mimetype="application/pdf", as_attachment=True, download_name=filename)



@app.route("/api/jobs", methods=["POST"])
def create_job():
    data = request.get_json(force=True)

    clinic = (data.get("clinic") or "").strip()
    job_type = (data.get("job_type") or "").strip()
    qty = int(data.get("qty") or 1)
    due_date_str = (data.get("due_date") or "").strip()
    note = (data.get("note") or "").strip()

    if not clinic:
        return jsonify({"error": "Müşteri adı boş olamaz"}), 400
    if job_type not in JOB_TYPES:
        return jsonify({"error": "Geçersiz iş türü"}), 400
    if qty <= 0:
        return jsonify({"error": "Adet 1 veya daha büyük olmalı"}), 400

    try:
        due_dt = datetime.fromisoformat(due_date_str).date()
    except Exception:
        return jsonify({"error": "Teslim tarihi YYYY-MM-DD formatında olmalı"}), 400

    existing = Clinic.query.filter_by(name=clinic).first()
    if not existing:
        existing = Clinic(name=clinic)
        db.session.add(existing)
        db.session.commit()

    # 🔑 FİYAT HESABI (YENİ İŞTE)
    price_row = ClinicPrice.query.filter_by(
        clinic_id=existing.id,
        job_type=job_type
    ).first()
    unit_price = price_row.unit_price if price_row else 0
    total_price = unit_price * qty

    job = Job(
        clinic=clinic,
        clinic_id=existing.id,
        job_type=job_type,
        qty=qty,
        due_date=due_dt,
        note=note,
        stage="tasarim",
        total_price=total_price
    )

    db.session.add(job)
    db.session.commit()

    return jsonify(job.to_dict()), 201


@app.route("/api/jobs/<int:job_id>/move", methods=["POST"])
def move_job(job_id: int):
    data = request.get_json(force=True)
    new_stage = (data.get("stage") or "").strip()

    if new_stage not in STAGES:
        return jsonify({"error": "Geçersiz aşama"}), 400

    job = Job.query.get_or_404(job_id)
    job.stage = new_stage
    db.session.commit()
    return jsonify(job.to_dict())
@app.route("/api/jobs/<int:job_id>", methods=["PUT"])
def update_job(job_id: int):
    data = request.get_json(force=True)
    job = Job.query.get_or_404(job_id)

    clinic = (data.get("clinic") or job.clinic).strip()
    job_type = (data.get("job_type") or job.job_type).strip()
    qty = int(data.get("qty") or job.qty)
    due_date_str = (data.get("due_date") or job.due_date.isoformat()).strip()
    note = (data.get("note") or "").strip()

    if not clinic:
        return jsonify({"error": "Müşteri adı boş olamaz"}), 400
    if job_type not in JOB_TYPES:
        return jsonify({"error": "Geçersiz iş türü"}), 400
    if qty <= 0:
        return jsonify({"error": "Adet 1 veya daha büyük olmalı"}), 400
    try:
        due_dt = datetime.fromisoformat(due_date_str).date()
    except Exception:
        return jsonify({"error": "Teslim tarihi YYYY-MM-DD formatında olmalı"}), 400

    # Müşteri değiştiyse clinic tablosunu da güncelle/oluştur
    c = Clinic.query.filter_by(name=clinic).first()
    if not c:
        c = Clinic(name=clinic)
        db.session.add(c)
        db.session.commit()

    job.clinic = clinic
    job.clinic_id = c.id
    job.job_type = job_type
    job.qty = qty
    job.due_date = due_dt
    job.note = note

    # fiyatı yeniden hesapla
    price_row = ClinicPrice.query.filter_by(clinic_id=c.id, job_type=job_type).first()
    unit_price = price_row.unit_price if price_row else 0
    job.total_price = unit_price * qty

    db.session.commit()
    return jsonify(job.to_dict())


# (Şimdilik arka plan kontrol API’leri - sonra menüye bağlayacağız)

@app.route("/api/jobs/<int:job_id>", methods=["DELETE"])
def delete_job(job_id: int):
    job = Job.query.get_or_404(job_id)

    # Arşive kopyala
    aj = ArchivedJob(
        original_job_id=job.id,
        clinic_id=job.clinic_id,
        clinic_name=job.clinic,
        job_type=job.job_type,
        qty=job.qty,
        due_date=job.due_date,
        note=job.note,
        stage=job.stage,
        total_price=job.total_price or 0,
        created_at=job.created_at,
        archived_reason="silindi"
    )
    db.session.add(aj)

    # Aktif kaydı sil
    db.session.delete(job)
    db.session.commit()

    return jsonify({"ok": True})



@app.route("/api/clinics", methods=["GET"])
def list_clinics():
    clinics = Clinic.query.order_by(Clinic.name.asc()).all()
    return jsonify([c.to_dict() for c in clinics])

@app.route("/api/prices/<int:clinic_id>", methods=["GET"])
def get_prices(clinic_id: int):
    prices = ClinicPrice.query.filter_by(clinic_id=clinic_id).all()
    return jsonify([
        {"job_type": p.job_type, "unit_price": p.unit_price}
        for p in prices
    ])

@app.route("/api/history", methods=["GET"])
def history():
    clinic_name = (request.args.get("clinic") or "").strip()

    q = ArchivedJob.query
    if clinic_name:
        q = q.filter(ArchivedJob.clinic_name == clinic_name)

    items = q.order_by(ArchivedJob.archived_at.desc()).all()
    return jsonify([a.to_dict() for a in items])


@app.route("/api/clinics/<int:clinic_id>", methods=["DELETE"])
def delete_clinic(clinic_id: int):
    c = Clinic.query.get_or_404(clinic_id)

    # 1) Aktif işleri arşive kopyala, sonra sil
    jobs = Job.query.filter_by(clinic_id=c.id).all()
    for job in jobs:
        aj = ArchivedJob(
            original_job_id=job.id,
            clinic_id=None,                 # müşteri silinecek, geçmiş bağı kopuk olsun
            clinic_name=job.clinic,         # isim geçmişte dursun
            job_type=job.job_type,
            qty=job.qty,
            due_date=job.due_date,
            note=job.note,
            stage=job.stage,
            total_price=job.total_price or 0,
            created_at=job.created_at,
            archived_reason="musteri_silindi"
        )
        db.session.add(aj)
        db.session.delete(job)

    # 2) Bu müşteriye bağlı geçmiş kayıtların clinic_id'sini kopar
    ArchivedJob.query.filter_by(clinic_id=c.id).update({"clinic_id": None})

    # 3) Ödemeleri sil
    Payment.query.filter_by(clinic_id=c.id).delete()

    # 4) Fiyatları sil
    ClinicPrice.query.filter_by(clinic_id=c.id).delete()

    # 5) Müşteriyi sil
    db.session.delete(c)
    db.session.commit()

    return jsonify({"ok": True})


@app.route("/api/prices/<int:clinic_id>", methods=["POST"])
def set_prices(clinic_id: int):
    data = request.get_json(force=True)
    items = data.get("items") or []

    clinic = Clinic.query.get_or_404(clinic_id)

    # Eski fiyatları sil, yenilerini yaz (basit ve sağlam)
    ClinicPrice.query.filter_by(clinic_id=clinic.id).delete()

    for it in items:
        jt = (it.get("job_type") or "").strip()
        up = float(it.get("unit_price") or 0)
        if jt in JOB_TYPES and up >= 0:
            db.session.add(ClinicPrice(clinic_id=clinic.id, job_type=jt, unit_price=up))

    db.session.commit()
    return jsonify({"ok": True})



@app.route("/api/payments", methods=["POST"])
def add_payment():
    data = request.get_json(force=True)
    clinic_name = (data.get("clinic") or "").strip()
    amount = float(data.get("amount") or 0)
    note = (data.get("note") or "").strip()

    if not clinic_name:
        return jsonify({"error": "Müşteri adı boş olamaz"}), 400
    if amount <= 0:
        return jsonify({"error": "Ödeme tutarı 0'dan büyük olmalı"}), 400

    clinic = Clinic.query.filter_by(name=clinic_name).first()
    if not clinic:
        clinic = Clinic(name=clinic_name)
        db.session.add(clinic)
        db.session.commit()

    p = Payment(clinic_id=clinic.id, amount=amount, note=note[:200])
    db.session.add(p)
    db.session.commit()
    return jsonify({"ok": True}), 201

@app.route("/api/balances", methods=["GET"])
def balances():
    result = []

    clinics = Clinic.query.all()
    for c in clinics:
        # Toplam iş tutarı
        active_total = sum(j.total_price or 0 for j in Job.query.filter_by(clinic_id=c.id).all())
        arch_total = sum(a.total_price or 0 for a in ArchivedJob.query.filter_by(clinic_id=c.id).all())
        total_jobs = active_total + arch_total

        # Toplam ödeme
        total_payments = sum(p.amount for p in c.payments)
        balance = total_jobs - total_payments

        result.append({
            "name": c.name,
            "total_jobs": total_jobs,
            "total_payments": total_payments,
            "balance": balance
        })

    return jsonify(result)


# ------------------------
# UI (Kanban)
# ------------------------
def render_layout(content_html, active="jobs"):
    return f"""
<!doctype html>
<html lang="tr">
<head>
<meta charset="utf-8">
<title>ERKURT DENTAL</title>
<style>
body{{margin:0;font-family:Arial;background:#f3f4f6}}
.wrapper{{display:flex;min-height:100vh}}
.sidebar{{width:220px;background:#111827;color:#fff;display:flex;flex-direction:column}}
.sidebar h2{{padding:16px;font-size:16px;margin:0;border-bottom:1px solid #1f2937}}
.sidebar a{{padding:14px 16px;color:#e5e7eb;text-decoration:none;font-weight:700}}
.sidebar a.active{{background:#1f2937}}
.sidebar a:hover{{background:#1f2937}}
.content{{flex:1;padding:20px}}
</style>
</head>
<body>
<div class="wrapper">
  <div class="sidebar">
    <h2>🦷 ERKURT DENTAL</h2>
    <a href="/" class="{ 'active' if active=='jobs' else '' }">📋 İşler</a>
    <a href="/clinics" class="{ 'active' if active=='clinics' else '' }">👤 Müşteriler</a>

    <a href="/balances" class="{ 'active' if active=='balances' else '' }">💰 Bakiyeler</a>
    <a href="/prices" class="{ 'active' if active=='prices' else '' }">🏷️ Fiyatlar</a>
    <a href="/history" class="{ 'active' if active=='history' else '' }">🕘 Geçmiş</a>


  </div>
  <div class="content">
    {content_html}
  </div>
</div>
</body>
</html>
"""
@app.route("/")
def jobs_page():
    content = """
  <style>
    .topbar{display:flex; align-items:center; justify-content:space-between; gap:10px; margin-bottom:12px;}
    .btn{cursor:pointer; border:none; border-radius:10px; padding:10px 12px; font-weight:800;}
    .btn-green{background:#22c55e;}
    .btn-gray{background:#374151; color:#fff;}
    .board{display:grid; grid-template-columns:repeat(4, minmax(240px, 1fr)); gap:12px;}
    .col{background:#fff; border-radius:14px; box-shadow:0 2px 10px rgba(0,0,0,.06); overflow:hidden; display:flex; flex-direction:column; min-height:70vh;}
    .colhead{padding:12px; font-weight:900; display:flex; justify-content:space-between; align-items:center; border-bottom:1px solid #eef0f3;}
    .badge{font-size:12px; background:#eef2ff; padding:4px 8px; border-radius:999px; font-weight:900;}
    .list{padding:10px; display:flex; flex-direction:column; gap:10px; flex:1;}
    .card{background:#fff; border:1px solid #e5e7eb; border-radius:14px; padding:10px; box-shadow:0 1px 8px rgba(0,0,0,.05);}
    .card .top{display:flex; justify-content:space-between; gap:10px; align-items:flex-start;}
    .clinic{font-weight:900; font-size:14px;}
    .meta{font-size:12px; color:#374151; margin-top:6px; line-height:1.3;}
    .due{font-weight:900; font-size:12px; padding:4px 8px; border-radius:999px; white-space:nowrap;}
    .due.today{background:#fde68a;}
    .due.over{background:#fecaca;}
    .due.ok{background:#e5e7eb;}
    .note{margin-top:8px; font-size:12px; color:#111827; background:#f3f4f6; padding:8px; border-radius:10px;}
    .dragOver{outline:2px dashed #60a5fa; outline-offset:-6px;}
    .hint{color:#9ca3af; font-size:12px; padding:10px 16px;}
    /* Modal */
    .modalBack{position:fixed; inset:0; background:rgba(0,0,0,.35); display:none; align-items:center; justify-content:center; padding:18px;}
    .modal{background:#fff; width:min(520px, 100%); border-radius:16px; box-shadow:0 10px 30px rgba(0,0,0,.25); overflow:hidden;}
    .modal header{background:#fff; color:#111827; border-bottom:1px solid #eef0f3;}
    .modal header h2{font-size:16px; margin:0;}
    .modal .content{padding:14px 16px;}
    .row{display:grid; grid-template-columns:1fr 1fr; gap:10px;}
    label{font-size:12px; font-weight:900; color:#374151; display:block; margin:10px 0 6px;}
    input, select, textarea{width:100%; padding:10px; border-radius:12px; border:1px solid #e5e7eb; outline:none; font-size:14px; box-sizing:border-box;}
    textarea{min-height:84px; resize:vertical;}
    .actions{display:flex; gap:10px; justify-content:flex-end; padding:12px 16px; border-top:1px solid #eef0f3; background:#fafafa;}
    .muted{background:#e5e7eb;}
    .small{font-size:12px; color:#6b7280;}
  </style>

  <div class="topbar">
    <div>
      <h2 style="margin:0;">İşler</h2>
      <div class="small">Kartı sürükleyip sütun değiştirerek aşamayı güncellersin.</div>
    </div>
    <div style="display:flex; gap:10px;">
      <button class="btn btn-gray" id="btnReload">Yenile</button>
      <button class="btn btn-green" id="btnNewJob">+ Yeni İş</button>
    </div>
  </div>

  <div class="board">
    <div class="col" data-stage="tasarim">
      <div class="colhead">Tasarımda <span class="badge" id="cnt-tasarim">0</span></div>
      <div class="list" id="list-tasarim"></div>
      <div class="hint">Sürükle bırak</div>
    </div>
    <div class="col" data-stage="uretim">
      <div class="colhead">Üretimde <span class="badge" id="cnt-uretim">0</span></div>
      <div class="list" id="list-uretim"></div>
      <div class="hint">Sürükle bırak</div>
    </div>
    <div class="col" data-stage="kontrol">
      <div class="colhead">Kontrolde <span class="badge" id="cnt-kontrol">0</span></div>
      <div class="list" id="list-kontrol"></div>
      <div class="hint">Sürükle bırak</div>
    </div>
    <div class="col" data-stage="teslim">
      <div class="colhead">Teslim <span class="badge" id="cnt-teslim">0</span></div>
      <div class="list" id="list-teslim"></div>
      <div class="hint">Teslim edilen işler</div>
    </div>
  </div>

  <div class="modalBack" id="modalBack">
    <div class="modal" onclick="event.stopPropagation()">
      <header style="display:flex; align-items:center; justify-content:space-between; padding:12px 16px;">
        <h2>Yeni İş Ekle</h2>
        <button class="btn muted" id="btnClose" style="padding:6px 10px;">✕</button>
      </header>
      <div class="content">
        <div class="row">
          <div>
            <label>Müşteri</label>
            <input id="clinic" placeholder="Örn: X Klinik" />
          </div>
          <div>
            <label>İş Türü</label>
            <select id="job_type"></select>
          </div>
        </div>

        <div class="row">
          <div>
            <label>Adet</label>
            <input id="qty" type="number" min="1" value="1" />
          </div>
          <div>
            <label>Teslim Tarihi</label>
            <input id="due_date" type="date" />
          </div>
        </div>

        <label>Not</label>
        <textarea id="note" placeholder="Renk, prova, özel istek..."></textarea>
        <div class="small" id="msg" style="margin-top:8px;"></div>
      </div>
      <div class="actions">
        <button class="btn muted" id="btnCancel">İptal</button>
        <button class="btn btn-green" id="btnSave">Kaydet</button>
      </div>
    </div>
  </div>

<script>
  // Eğer bu alert gelmiyorsa JS hiç çalışmıyordur
  console.log("Jobs JS loaded");

  function qs(id){ return document.getElementById(id); }

  function escapeHtml(s){
    return String(s)
      .replaceAll('&','&amp;')
      .replaceAll('<','&lt;')
      .replaceAll('>','&gt;')
      .replaceAll('"','&quot;')
      .replaceAll("'","&#039;");
  }

  function cardHTML(j){
    const dueClass = j.is_overdue ? 'over' : (j.is_due_today ? 'today' : 'ok');
    const dueText = j.is_overdue ? 'Gecikti' : (j.is_due_today ? 'Bugün' : j.due_date);
    const note = (j.note || '').trim();

    return `
      <div class="card" draggable="true" data-id="${j.id}" ondragstart="onDragStart(event)">
        <div class="top">
          <div>
            <div class="clinic">${escapeHtml(j.clinic)}</div>
            <div class="meta">${escapeHtml(j.job_type)} • ${j.qty} adet • ${Number(j.total_price||0).toFixed(2)}</div>
          </div>
          <div class="due ${dueClass}" title="Teslim: ${j.due_date}">${escapeHtml(dueText)}</div>
        </div>
        ${note ? `<div class="note">${escapeHtml(note)}</div>` : ``}
        <div style="margin-top:8px; display:flex; justify-content:flex-end; gap:8px;">
  <button onclick="openEdit(${j.id})" style="padding:6px 10px; border:none; border-radius:8px; background:#374151; color:#fff; font-weight:700; cursor:pointer;">
    Düzenle
  </button>
  <button onclick="deleteJob(${j.id})" style="padding:6px 10px; border:none; border-radius:8px; background:#ef4444; color:#fff; font-weight:800; cursor:pointer;">
    Sil
  </button>
</div>

      </div>
    `;
  }
  let ALL_JOBS = [];

  let draggingId = null;

  function onDragStart(ev){
    draggingId = ev.target.closest('.card')?.dataset?.id;
    ev.dataTransfer.setData('text/plain', draggingId);
  }

  async function loadMeta(){
    const r = await fetch('/api/meta');
    const meta = await r.json();
    const sel = qs('job_type');
    sel.innerHTML = '';
    meta.job_types.forEach(t=>{
      const o = document.createElement('option');
      o.value = t; o.textContent = t;
      sel.appendChild(o);
    });

    const today = new Date();
    const yyyy = today.getFullYear();
    const mm = String(today.getMonth()+1).padStart(2,'0');
    const dd = String(today.getDate()).padStart(2,'0');
    qs('due_date').value = `${yyyy}-${mm}-${dd}`;
  }

  async function reloadAll(){
    const r = await fetch('/api/jobs');
    const jobs = await r.json();
    ALL_JOBS = jobs;


    const buckets = {tasarim:[], uretim:[], kontrol:[], teslim:[]};
    jobs.forEach(j => buckets[j.stage]?.push(j));

    for (const st of Object.keys(buckets)){
      const list = qs(`list-${st}`);
      list.innerHTML = buckets[st].map(cardHTML).join('');
      qs(`cnt-${st}`).textContent = buckets[st].length;
    }
  }

  document.querySelectorAll('.col').forEach(col=>{
    col.addEventListener('dragover', (ev)=>{ ev.preventDefault(); col.classList.add('dragOver'); });
    col.addEventListener('dragleave', ()=> col.classList.remove('dragOver'));
    col.addEventListener('drop', async (ev)=>{
      ev.preventDefault();
      col.classList.remove('dragOver');
      const id = ev.dataTransfer.getData('text/plain') || draggingId;
      const stage = col.dataset.stage;
      if(!id || !stage) return;

      await fetch(`/api/jobs/${id}/move`, {
        method:'POST',
        headers:{'Content-Type':'application/json'},
        body: JSON.stringify({stage})
      });

      await reloadAll();
    });
  });

  function openModal(){
    qs('msg').textContent = '';
    qs('clinic').value = '';
    qs('qty').value = 1;
    qs('note').value = '';
    qs('modalBack').style.display = 'flex';
    qs('clinic').focus();
  }

  function closeModal(){
    qs('modalBack').style.display = 'none';
  }

  async function createJob(){
    qs('msg').textContent = '';
    const payload = {
      clinic: qs('clinic').value,
      job_type: qs('job_type').value,
      qty: Number(qs('qty').value || 1),
      due_date: qs('due_date').value,
      note: qs('note').value
    };

    const r = await fetch('/api/jobs', {
      method:'POST',
      headers:{'Content-Type':'application/json'},
      body: JSON.stringify(payload)
    });

    if(!r.ok){
      const err = await r.json().catch(()=>({error:'Hata'}));
      qs('msg').textContent = err.error || 'Hata';
      return;
    }
    closeModal();
    await reloadAll();
  }
  async function openEdit(id){
  const j = ALL_JOBS.find(x => x.id == id);
  if(!j){ alert("Kayıt bulunamadı"); return; }

  const clinic = prompt("Müşteri:", j.clinic);
  if(clinic === null) return;

  const job_type = prompt("İş türü (aynı yaz):", j.job_type);
  if(job_type === null) return;

  const qty = prompt("Adet:", String(j.qty));
  if(qty === null) return;

  const due_date = prompt("Teslim tarihi (YYYY-MM-DD):", j.due_date);
  if(due_date === null) return;

  const note = prompt("Not:", j.note || "");
  if(note === null) return;

  const r = await fetch(`/api/jobs/${id}`, {
    method:'PUT',
    headers:{'Content-Type':'application/json'},
    body: JSON.stringify({ clinic, job_type, qty:Number(qty), due_date, note })
  });

  if(!r.ok){
    const err = await r.json().catch(()=>({error:"Hata"}));
    alert(err.error || "Güncellenemedi");
    return;
  }

  await reloadAll();
}

async function deleteJob(id){
  if(!confirm("Bu işi silmek istiyor musun? (Geçmişe kaydedilecek)")) return;
  const r = await fetch(`/api/jobs/${id}`, { method:'DELETE' });
  if(!r.ok){
    const err = await r.json().catch(()=>({error:"Silinemedi"}));
    alert(err.error || "Silinemedi");
    return;
  }
  await reloadAll();
}

  // Eventleri burada bağla (kesin)
  qs('btnNewJob').onclick = openModal;
  qs('btnReload').onclick = reloadAll;
  qs('btnClose').onclick = closeModal;
  qs('btnCancel').onclick = closeModal;
  qs('btnSave').onclick = createJob;
  qs('modalBack').onclick = closeModal;

  (async function init(){
    await loadMeta();
    await reloadAll();
  })();
</script>
"""
    return render_layout(content, active="jobs")



@app.route("/history")
def history_page():
    content = """
<h2 style="margin:0 0 12px 0;">Geçmiş İşler</h2>
<div style="display:flex; gap:10px; align-items:center; flex-wrap:wrap; margin:10px 0 12px 0;">
  <select id="customer" style="padding:10px; border-radius:10px; border:1px solid #e5e7eb; min-width:260px;"></select>

  <input id="dateFrom" type="date" style="padding:10px; border-radius:10px; border:1px solid #e5e7eb;">
  <input id="dateTo" type="date" style="padding:10px; border-radius:10px; border:1px solid #e5e7eb;">

  <button onclick="loadHistory()" style="background:#374151; color:#fff; border:none; padding:10px 12px; border-radius:10px; font-weight:800; cursor:pointer;">
    Göster
  </button>

  <button onclick="downloadPDF()" style="background:#2563eb; color:#fff; border:none; padding:10px 12px; border-radius:10px; font-weight:900; cursor:pointer;">
    PDF Al
  </button>
</div>


<div style="color:#6b7280; font-size:12px; margin-bottom:10px;">
Silinen işler burada kayıtlı kalır. (Bir sonraki adımda PDF/çıktı ekleyeceğiz.)
</div>

<table style="width:100%; border-collapse:collapse; background:#fff; border-radius:14px; overflow:hidden;">
  <thead>
    <tr style="background:#f9fafb;">
      <th style="padding:12px; text-align:left;">Müşteri</th>
      <th style="padding:12px; text-align:left;">İş Türü</th>
      <th style="padding:12px; text-align:right;">Adet</th>
      <th style="padding:12px; text-align:right;">Tutar</th>
      <th style="padding:12px; text-align:left;">Arşiv Tarihi</th>
    </tr>
  </thead>
  <tbody id="rows"></tbody>
</table>

<script>
function escapeHtml(s){
  return String(s)
    .replaceAll('&','&amp;')
    .replaceAll('<','&lt;')
    .replaceAll('>','&gt;')
    .replaceAll('"','&quot;')
    .replaceAll("'","&#039;");
}

async function fillCustomers(){
  const customers = await (await fetch('/api/clinics')).json();
  const sel = document.getElementById('customer');
  sel.innerHTML = '';

  const o0 = document.createElement('option');
  o0.value = '';
  o0.textContent = 'Müşteri seç...';
  sel.appendChild(o0);

  customers.forEach(c=>{
    const o = document.createElement('option');
    o.value = c.name;
    o.textContent = c.name;
    sel.appendChild(o);
  });
}

async function loadHistory(){
  const sel = document.getElementById('customer');
  const name = sel ? sel.value : '';

  const tbody = document.getElementById('rows');
  tbody.innerHTML = '';

  if(!name){
    tbody.innerHTML = "<tr><td colspan='5' style='padding:14px;color:#6b7280'>Müşteri seç</td></tr>";
    return;
  }

  const r = await fetch('/api/history?clinic=' + encodeURIComponent(name));
  const data = await r.json();

  if(!data.length){
    tbody.innerHTML = "<tr><td colspan='5' style='padding:14px;color:#6b7280'>Bu müşteri için geçmiş yok</td></tr>";
    return;
  }

  data.forEach(x=>{
    const tr = document.createElement('tr');
    tr.innerHTML = `
      <td style="padding:12px; font-weight:800;">${escapeHtml(x.clinic_name)}</td>
      <td style="padding:12px;">${escapeHtml(x.job_type)}</td>
      <td style="padding:12px; text-align:right;">${x.qty}</td>
      <td style="padding:12px; text-align:right;">${Number(x.total_price||0).toFixed(2)}</td>
      <td style="padding:12px;">${escapeHtml(x.archived_at)}</td>
    `;
    tbody.appendChild(tr);
  });
}

(async function initHistory(){
  await fillCustomers();
  const today = new Date();
  const yyyy = today.getFullYear();
  const mm = String(today.getMonth()+1).padStart(2,'0');
  const dd = String(today.getDate()).padStart(2,'0');
  document.getElementById('dateTo').value = `${yyyy}-${mm}-${dd}`;

})();

function downloadPDF(){
  const sel = document.getElementById('customer');
  const name = sel ? sel.value : '';
  if(!name){
    alert("PDF için müşteri seç");
    return;
  }

  const from = document.getElementById('dateFrom')?.value || '';
  const to = document.getElementById('dateTo')?.value || '';

  const url = '/history/pdf?clinic=' + encodeURIComponent(name)
            + '&from=' + encodeURIComponent(from)
            + '&to=' + encodeURIComponent(to);

  window.open(url, '_blank');
}


</script>
"""
    return render_layout(content, active="history")


@app.route("/clinics")
def clinics_page():
    content = """
<h2 style="margin:0 0 10px 0;">Müşteriler</h2>


<div style="display:flex; gap:10px; flex-wrap:wrap; align-items:center; margin-bottom:14px;">
  <input id="newClinic" placeholder="Yeni Müşteri adı" style="padding:10px; border-radius:10px; border:1px solid #e5e7eb; min-width:260px;">
  <button onclick="addClinic()" style="background:#22c55e; border:none; padding:10px 12px; border-radius:10px; font-weight:800; cursor:pointer;">+ Müşteri Ekle</button>
  <span id="msg" style="font-size:12px; color:#6b7280;"></span>
</div>

<div id="list" style="display:grid; grid-template-columns:repeat(auto-fill, minmax(260px, 1fr)); gap:12px;"></div>

<script>
async function loadClinics(){
  const r = await fetch('/api/clinics');
  const data = await r.json();

  const list = document.getElementById('list');
  list.innerHTML = '';

  if(!data.length){
    list.innerHTML = "<div style='color:#6b7280'>Henüz müşteri yok. İş ekleyince otomatik oluşur.</div>";
    return;
  }

  data.forEach(c=>{
    const div = document.createElement('div');
    div.style.background = '#fff';
    div.style.border = '1px solid #e5e7eb';
    div.style.borderRadius = '14px';
    div.style.padding = '12px';
    div.style.boxShadow = '0 1px 8px rgba(0,0,0,.05)';
    div.innerHTML = `
  <div style="font-weight:900;">👤 ${escapeHtml(c.name)}</div>

  <div style="font-size:12px; color:#6b7280; margin-top:6px;">
    Müşteri kayıtlı
  </div>

  <div style="margin-top:10px; display:flex; justify-content:flex-end;">
    <button onclick="deleteCustomer(${c.id}, '${escapeJs(c.name)}')"
      style="padding:6px 10px; border:none; border-radius:8px;
             background:#ef4444; color:#fff; font-weight:800; cursor:pointer;">
      Sil
    </button>
  </div>
`;

    list.appendChild(div);
  });
}

function escapeHtml(s){
  return String(s)
    .replaceAll('&','&amp;')
    .replaceAll('<','&lt;')
    .replaceAll('>','&gt;')
    .replaceAll('"','&quot;')
    .replaceAll("'","&#039;");
}

async function addClinic(){
  const name = document.getElementById('newClinic').value.trim();
  const msg = document.getElementById('msg');
  msg.textContent = '';
  if(!name){ msg.textContent = "Müşteri adı boş olamaz"; return; }

  // Şimdilik: klinik eklemek için en basit yöntem: 0 tutarlı bir ödeme API'si kullanmayalım.
  // Bunun yerine yeni bir endpoint ekleyeceğiz. Şimdilik kullanıcıya bilgi veriyoruz:
  msg.textContent = "Müşteriler şu an iş ekleyince otomatik oluşuyor. (Bir sonraki adımda Müşteri Ekle butonunu aktif edeceğiz.)";
}

loadClinics();

function escapeJs(s){
  return String(s).replaceAll("\\\\","\\\\\\\\").replaceAll("'","\\\\'");
}

async function deleteCustomer(id, name){
  if(!confirm(name + " müşterisini silmek istiyor musun? (İşi/ödemesi varsa silinmez)")) return;

  const r = await fetch(`/api/clinics/${id}?force=1`, { method:'DELETE' });

  if(!r.ok){
    const err = await r.json().catch(()=>({error:"Silinemedi"}));
    alert(err.error || "Silinemedi");
    return;
  }

  loadClinics(); // listeyi yenile
}


</script>
"""
    return render_layout(content, active="clinics")


@app.route("/balances")
def balances_page():
    content = """
<h2 style="margin:0 0 12px 0;">Bakiyeler</h2>

<table style="width:100%; border-collapse:collapse; background:#fff; border-radius:14px; overflow:hidden;">
  <thead>
    <tr style="background:#f9fafb;">
      <th style="padding:12px; text-align:left;">Müşteri</th>
      <th style="padding:12px; text-align:right;">Toplam İş</th>
      <th style="padding:12px; text-align:right;">Toplam Ödeme</th>
      <th style="padding:12px; text-align:right;">Kalan</th>
    </tr>
  </thead>
  <tbody id="rows"></tbody>
</table>

<script>
async function loadBalances(){
  const r = await fetch('/api/balances');
  const data = await r.json();
  const tbody = document.getElementById('rows');
  tbody.innerHTML = '';

  if(!data.length){
    tbody.innerHTML = "<tr><td colspan='4' style='padding:14px;color:#6b7280'>Henüz kayıt yok</td></tr>";
    return;
  }

  data.forEach(b=>{
    const tr = document.createElement('tr');
    tr.innerHTML = `
      <td style="padding:12px; font-weight:800;">
        ${escapeHtml(b.name)}
        <div>
          <button onclick="openPay('${escapeJs(b.name)}')" style="margin-top:6px; padding:6px 10px; border:none; border-radius:8px; background:#2563eb; color:#fff; font-weight:700; cursor:pointer;">
            Ödeme Ekle
          </button>
        </div>
      </td>
      <td style="padding:12px; text-align:right;">${Number(b.total_jobs).toFixed(2)}</td>
      <td style="padding:12px; text-align:right;">${Number(b.total_payments).toFixed(2)}</td>
      <td style="padding:12px; text-align:right; font-weight:900; color:${b.balance>0?'#dc2626':'#16a34a'}">
        ${Number(b.balance).toFixed(2)}
      </td>
    `;
    tbody.appendChild(tr);
  });
}

function escapeHtml(s){
  return String(s)
    .replaceAll('&','&amp;')
    .replaceAll('<','&lt;')
    .replaceAll('>','&gt;')
    .replaceAll('"','&quot;')
    .replaceAll("'","&#039;");
}

// Button içine isim güvenli gitsin diye
function escapeJs(s){
  return String(s).replaceAll("\\\\","\\\\\\\\").replaceAll("'","\\\\'");
}

async function openPay(name){
  const amount = prompt(name + " için ödeme tutarı gir:");
  if(!amount) return;

  const note = prompt("Not (nakit, havale vs.)") || "";

  const r = await fetch('/api/payments', {
    method:'POST',
    headers:{'Content-Type':'application/json'},
    body: JSON.stringify({ clinic: name, amount: amount, note: note })
  });

  if(!r.ok){
    const err = await r.json().catch(()=>({error:"Ödeme eklenemedi"}));
    alert(err.error || "Ödeme eklenemedi");
    return;
  }

  await loadBalances();
}

loadBalances();
</script>
"""
    return render_layout(content, active="balances")

@app.route("/prices")
def prices_page():
    content = """
<h2 style="margin:0 0 12px 0;">Fiyatlar</h2>
<div style="color:#6b7280; font-size:12px; margin-bottom:10px;">
Müşteri seç → iş türlerine fiyat gir → Kaydet.
</div>

<div style="display:flex; gap:10px; align-items:center; flex-wrap:wrap; margin-bottom:12px;">
  <select id="customer" style="padding:10px; border-radius:10px; border:1px solid #e5e7eb; min-width:260px;"></select>
  <button onclick="loadCustomerPrices()" style="background:#374151; color:#fff; border:none; padding:10px 12px; border-radius:10px; font-weight:800; cursor:pointer;">Yükle</button>
  <button onclick="saveCustomerPrices()" style="background:#22c55e; border:none; padding:10px 12px; border-radius:10px; font-weight:800; cursor:pointer;">Kaydet</button>
  <span id="msg" style="font-size:12px; color:#6b7280;"></span>
</div>

<table style="width:100%; border-collapse:collapse; background:#fff; border-radius:14px; overflow:hidden;">
  <thead>
    <tr style="background:#f9fafb;">
      <th style="padding:12px; text-align:left;">İş Türü</th>
      <th style="padding:12px; text-align:right;">Birim Fiyat</th>
    </tr>
  </thead>
  <tbody id="rows"></tbody>
</table>

<script>
let JOB_TYPES = [];

async function init(){
  const meta = await (await fetch('/api/meta')).json();
  JOB_TYPES = meta.job_types;

  const customers = await (await fetch('/api/clinics')).json();
  const sel = document.getElementById('customer');
  sel.innerHTML = '';
  customers.forEach(c=>{
    const o = document.createElement('option');
    o.value = c.id;
    o.textContent = c.name;
    sel.appendChild(o);
  });

  renderRows({});
}

function renderRows(priceMap){
  const tbody = document.getElementById('rows');
  tbody.innerHTML = '';
  JOB_TYPES.forEach(jt=>{
    const tr = document.createElement('tr');
    const val = (priceMap[jt] ?? "");
    tr.innerHTML = `
      <td style="padding:12px; font-weight:800;">${escapeHtml(jt)}</td>
      <td style="padding:12px; text-align:right;">
        <input data-jt="${escapeHtml(jt)}" value="${val}" placeholder="0"
          style="width:140px; text-align:right; padding:10px; border-radius:10px; border:1px solid #e5e7eb;">
      </td>
    `;
    tbody.appendChild(tr);
  });
}

function escapeHtml(s){
  return String(s)
    .replaceAll('&','&amp;')
    .replaceAll('<','&lt;')
    .replaceAll('>','&gt;')
    .replaceAll('"','&quot;')
    .replaceAll("'","&#039;");
}

async function loadCustomerPrices(){
  const id = document.getElementById('customer').value;
  const msg = document.getElementById('msg');
  msg.textContent = 'Yükleniyor...';

  const arr = await (await fetch(`/api/prices/${id}`)).json();
  const map = {};
  arr.forEach(p=> map[p.job_type] = p.unit_price);

  renderRows(map);
  msg.textContent = 'Yüklendi.';
}

async function saveCustomerPrices(){
  const id = document.getElementById('customer').value;
  const msg = document.getElementById('msg');
  msg.textContent = 'Kaydediliyor...';

  const inputs = Array.from(document.querySelectorAll('input[data-jt]'));
  const items = inputs.map(i=>({
    job_type: i.getAttribute('data-jt'),
    unit_price: i.value === "" ? 0 : Number(i.value)
  }));

  const r = await fetch(`/api/prices/${id}`, {
    method:'POST',
    headers:{'Content-Type':'application/json'},
    body: JSON.stringify({items})
  });

  if(!r.ok){
    msg.textContent = 'Hata oldu.';
    return;
  }
  msg.textContent = 'Kaydedildi ✅';
}

init();
</script>
"""
    return render_layout(content, active="prices")


if __name__ == "__main__":
    with app.app_context():
        db.create_all()

    app.run(host="0.0.0.0", port=5000, debug=False)
