# HW Warehouse

إدارة مخزن أجهزة الشبكات والمستلزمات. الواجهة React، والسيرفر FastAPI، والبيانات في PostgreSQL مركزية يقدر أكثر من سيرفر يشتغل عليها.

| المجلد | المحتوى |
|---|---|
| `backend/` | الـ API والاختبارات |
| `frontend/` | واجهة React |
| `database/` | ملفات تجهيز الداتا بيز المركزية |
| `deploy/` | ملفات النشر على Ubuntu 24.04 |

## التشغيل على جهاز التطوير

```bash
cd backend
python -m venv .venv
.venv/Scripts/pip install -r requirements-dev.txt     # على Linux: .venv/bin/pip
cp ../.env.example ../.env    # اكتب بيانات الداتا بيز، وفعّل COOKIE_SECURE=0
.venv/Scripts/python -m app.cli check-db
.venv/Scripts/python -m uvicorn app.main:app --port 8000

cd ../frontend
npm ci
npm run dev
```

## الاختبارات

محتاجة PostgreSQL مؤقتة، **وليس الداتا بيز المركزية**. كل تشغيلة بتعمل schema مؤقت وتمسحه.

```bash
cd backend
TEST_DATABASE_URL=postgresql://... python -m pytest -n 4 --dist loadfile
```

## التسطيب على Ubuntu 24.04 (على كل سيرفر)

```bash
git clone REPO_URL hw-warehouse && cd hw-warehouse
cp .env.example .env
nano .env
sudo bash install.sh
```

`.env` هو الملف الوحيد اللي بيتعدل. السكربت بيعمل الباقي: البرامج المطلوبة، بناء الواجهة، الجداول، الخدمة، nginx، وHTTPS. في الآخر بيطبع باسورد الأدمن المؤقت مرة واحدة. لو غيرت حاجة في `.env` بعد كده، شغّل `install.sh` تاني.

السيرفر محتاج إنترنت وقت التسطيب والتحديث (Ubuntu و npm و PyPI و nodejs.org).

### الداتا بيز المركزية

التطبيق بيشتغل جوه schema خاص به ولا يلمس غيره. المستخدم والـ schema بيتعملوا مرة واحدة، بواحدة من الطريقتين:

- اكتب `DB_ADMIN_USER` و`DB_ADMIN_PASSWORD` (superuser) في `.env` على أول سيرفر. السكربت بيستخدمهم مرة واحدة وبيمسح الباسورد من الملف.
- أو مسؤول الداتا بيز يشغّل `database/01_setup.sql` ويحدد الباسورد.

ملاحظات:

- كل سيرفر بيستخدم حتى 11 اتصال (`DB_POOL_SIZE` + اتصال للتحديث اللحظي).
- لو فيه PgBouncer، لازم يكون session mode: التحديث اللحظي (`LISTEN`) لا يعمل في transaction mode.

### الدخول بحسابات Active Directory

اختياري. الدخول يكون لأعضاء جروب واحد في الـ AD (ومعاه الجروبات اللي جواه)، والأدوار والصلاحيات تتحدد من صفحة المستخدمين في التطبيق.

1. في الـ AD: اعمل جروب، مثلًا `HW-Warehouse-Users`، وضيف الناس فيه. اعمل يوزر عادي للقراءة، مثلًا `svc-hwwarehouse`.
2. السيرفر لازم يوصل للـ Domain Controller باسمه على بورت 636 (LDAPS)، ويثق في شهادة الـ Root CA:

```bash
sudo cp root-ca.crt /usr/local/share/ca-certificates/company-root-ca.crt    # صيغة PEM
sudo update-ca-certificates
```

3. املأ `AD_SERVER` و`AD_DOMAIN` و`AD_GROUP` و`AD_BIND_USER` و`AD_BIND_PASSWORD` في `.env`، وشغّل `sudo bash install.sh`.

ملاحظات:

- أعضاء الجروب بيظهروا لوحدهم في صفحة المستخدمين بحالة `معلّق`، أول ما السيرفر يشتغل وكل 5 دقائق. محدش يدخل قبل ما الأدمن يحدد صلاحياته ويفعّله.
- عشان تمنع عضو في الجروب، عطّل حسابه. لو مسحته هيرجع `معلّق` في المزامنة اللي بعدها.
- الأدمن المحلي فقط هو اللي يفضل يدخل بباسورد التطبيق، عشان يقدر يدخل لو الـ AD وقع. باقي الحسابات المحلية تقف. لو اسم واحد منها مطابق لاسمه في الـ AD، يترحّل بصلاحياته بعد موافقة الأدمن.
- اللي يتشال من الجروب أو يتقفل حسابه يخرج خلال 5 دقائق. لو الـ AD مش متاح، اللي داخلين بيفضلوا داخلين.
- الـ Primary Group بتاع اليوزر (عادةً `Domain Users`) لا ينفع في `AD_GROUP`.

### نقل المستخدمين من النسخة القديمة

سيب `ADMIN_USER` فاضي في `.env` قبل التسطيب، وبعده:

```bash
sudo install -o hwapp -m 600 warehouse.db /opt/hw-warehouse/old.db
sudo bash deploy/manage.sh import-sqlite /opt/hw-warehouse/old.db
```

## التحديث

```bash
sudo bash update.sh
```

بيسحب آخر نسخة من GitHub، ويبنيها جنب النسخة الشغالة، ويحدّث الجداول، وبعدها يبدّل. لو النسخة الجديدة ما اشتغلتش بيرجّع القديمة لوحده. شغّله على كل سيرفر، واحد ورا التاني.

أي تعديل في الجداول بيتكتب في ملف جديد داخل `backend/app/migrations/`، والشرح هناك.

التحديث لا يأخذ نسخة احتياطية من الداتا بيز، فخدها قبله.

## أوامر مفيدة

```bash
sudo bash deploy/manage.sh check-db            # فحص الاتصال بالداتا بيز
sudo bash deploy/manage.sh check-ad            # فحص Active Directory ومين مسموح له
sudo bash deploy/manage.sh create-admin NAME   # أدمن جديد
sudo journalctl -u hw-warehouse -n 50          # اللوج
```

## النسخ الاحتياطي

البيانات كلها، ومعاها الصور، في schema واحد:

```bash
pg_dump -h DB_HOST -U hw_warehouse -d DB_NAME --schema=hw_warehouse --format=custom --file=hw_$(date +%F).dump
```
