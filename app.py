import os
import re
import secrets
import time
import uuid
from collections import deque
from datetime import datetime
from functools import wraps
from threading import Lock
from urllib.parse import quote, unquote, urlparse
import click
from dotenv import load_dotenv
from werkzeug.middleware.proxy_fix import ProxyFix
from werkzeug.security import generate_password_hash, check_password_hash
from werkzeug.utils import secure_filename
from flask_sqlalchemy import SQLAlchemy
from flask_migrate import Migrate
from flask_wtf.csrf import CSRFProtect
from sqlalchemy import or_, desc, func, text, inspect
from sqlalchemy.exc import SQLAlchemyError

from flask import Flask, flash, render_template, request, redirect, session, url_for, jsonify, abort, send_from_directory, make_response

load_dotenv()

app = Flask(__name__)


def is_production_env():
    return (
        os.environ.get("FLASK_ENV", "").strip().lower() == "production"
        or bool(os.environ.get("RENDER", "").strip())
    )


def normalize_database_url(raw_url, require_configured=None):
    """Normalizes Render/Neon PostgreSQL URLs for SQLAlchemy 2.0 + psycopg3, defaulting to local SQLite in dev."""
    must_configure = is_production_env() if require_configured is None else bool(require_configured)
    if not raw_url or not str(raw_url).strip():
        if must_configure:
            raise RuntimeError("DATABASE_URL environment variable must be configured in production.")
        return "sqlite:///zachify.db"
    url = str(raw_url).strip()
    if url.startswith("postgres://"):
        url = "postgresql+psycopg://" + url[len("postgres://"):]
    elif url.startswith("postgresql://"):
        url = "postgresql+psycopg://" + url[len("postgresql://"):]

    if must_configure and not url.startswith("postgresql+psycopg://"):
        raise RuntimeError(
            "Production DATABASE_URL must use a PostgreSQL connection scheme (postgres://, postgresql://, or postgresql+psycopg://)."
        )
    return url


def should_seed_default_products():
    """Seed sample products only in local development unless explicitly configured via SEED_DEFAULT_PRODUCTS."""
    explicit = os.environ.get("SEED_DEFAULT_PRODUCTS", "").strip().lower()
    if explicit in ("1", "true", "yes", "on"):
        return True
    if explicit in ("0", "false", "no", "off"):
        return False
    return not is_production_env()


_env_secret_key = os.environ.get("SECRET_KEY", "").strip()
if _env_secret_key:
    app.config["SECRET_KEY"] = _env_secret_key
elif is_production_env():
    raise RuntimeError("SECRET_KEY environment variable must be set in production.")
else:
    # Ephemeral secret per dev process tree so no static secret is hardcoded in source.
    os.environ.setdefault("SECRET_KEY", secrets.token_hex(32))
    app.config["SECRET_KEY"] = os.environ["SECRET_KEY"]

_database_uri = normalize_database_url(os.environ.get("DATABASE_URL"))
app.config["SQLALCHEMY_DATABASE_URI"] = _database_uri
app.config["SQLALCHEMY_TRACK_MODIFICATIONS"] = False
if not _database_uri.startswith("sqlite"):
    app.config["SQLALCHEMY_ENGINE_OPTIONS"] = {
        "pool_pre_ping": True,
        "pool_recycle": 300,
    }

app.config["MAX_CONTENT_LENGTH"] = 8 * 1024 * 1024  # 8MB max upload
app.config["SESSION_COOKIE_HTTPONLY"] = True
app.config["SESSION_COOKIE_SAMESITE"] = os.environ.get("SESSION_COOKIE_SAMESITE", "Lax")

_cookie_secure_env = os.environ.get("SESSION_COOKIE_SECURE", "").strip().lower()
if _cookie_secure_env in ("1", "true", "yes"):
    app.config["SESSION_COOKIE_SECURE"] = True
elif _cookie_secure_env in ("0", "false", "no"):
    app.config["SESSION_COOKIE_SECURE"] = False
elif is_production_env():
    app.config["SESSION_COOKIE_SECURE"] = True
    app.config["PREFERRED_URL_SCHEME"] = "https"

if is_production_env() or os.environ.get("PROXY_FIX_ENABLED", "").strip().lower() in ("1", "true", "yes"):
    app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1, x_prefix=1)

csrf = CSRFProtect(app)

PAYMENT_UPLOAD_FOLDER = os.path.join(app.instance_path, "private_uploads", "payments")
LEGACY_PAYMENT_UPLOAD_FOLDER = os.path.join(app.root_path, "static", "uploads", "payments")
QR_UPLOAD_FOLDER = os.path.join(app.root_path, "static", "uploads", "qr")
PRODUCT_UPLOAD_FOLDER = os.path.join(app.root_path, "static", "images", "products")
ALLOWED_IMAGE_EXTENSIONS = {"png", "jpg", "jpeg", "webp"}

os.makedirs(PAYMENT_UPLOAD_FOLDER, exist_ok=True)
os.makedirs(QR_UPLOAD_FOLDER, exist_ok=True)
os.makedirs(PRODUCT_UPLOAD_FOLDER, exist_ok=True)


def is_cloudinary_configured():
    """Returns True when valid Cloudinary credentials are provided via CLOUDINARY_URL or individual keys."""
    cld_url = os.environ.get("CLOUDINARY_URL", "").strip()
    if cld_url:
        parsed = urlparse(cld_url)
        return bool(
            parsed.scheme == "cloudinary"
            and parsed.hostname
            and parsed.username
            and parsed.password
        )
    return bool(
        os.environ.get("CLOUDINARY_CLOUD_NAME", "").strip()
        and os.environ.get("CLOUDINARY_API_KEY", "").strip()
        and os.environ.get("CLOUDINARY_API_SECRET", "").strip()
    )


def ensure_cloudinary_configured_for_production():
    """Fails clearly in production if Cloudinary credentials are missing or invalid."""
    if is_production_env() and not is_cloudinary_configured():
        raise RuntimeError(
            "Cloudinary configuration is required in production. "
            "Set CLOUDINARY_URL or CLOUDINARY_CLOUD_NAME, CLOUDINARY_API_KEY, and CLOUDINARY_API_SECRET."
        )


def _configure_cloudinary():
    import cloudinary
    cld_url = os.environ.get("CLOUDINARY_URL", "").strip()
    if cld_url:
        parsed = urlparse(cld_url)
        cloud_name = parsed.netloc.rsplit("@", 1)[-1]
        cloudinary.config(
            cloud_name=cloud_name,
            api_key=unquote(parsed.username or ""),
            api_secret=unquote(parsed.password or ""),
            secure=True,
        )
    else:
        cloudinary.config(
            cloud_name=os.environ.get("CLOUDINARY_CLOUD_NAME", "").strip(),
            api_key=os.environ.get("CLOUDINARY_API_KEY", "").strip(),
            api_secret=os.environ.get("CLOUDINARY_API_SECRET", "").strip(),
            secure=True,
        )
    return cloudinary


ensure_cloudinary_configured_for_production()


def upload_image_asset(file_storage, category):
    """
    Uploads an image to Cloudinary when configured, or stores it safely on local disk during development.
    Payment screenshots use Cloudinary private delivery or private local storage (never public static URLs).
    """
    ext = file_storage.filename.rsplit(".", 1)[1].lower()
    file_storage.stream.seek(0)

    if category == "product":
        prefix = "prod_"
        folder = "zachify/products"
        cld_type = "upload"
        local_dir = PRODUCT_UPLOAD_FOLDER
    elif category == "qr":
        prefix = "upi_qr_"
        folder = "zachify/qr"
        cld_type = "upload"
        local_dir = QR_UPLOAD_FOLDER
    elif category == "payment":
        prefix = "pay_scr_"
        folder = "zachify/payments"
        cld_type = "private"
        local_dir = PAYMENT_UPLOAD_FOLDER
    else:
        raise ValueError(f"Unsupported upload category: {category}")

    unique_name = f"{prefix}{uuid.uuid4().hex[:12]}"

    ensure_cloudinary_configured_for_production()

    if is_cloudinary_configured():
        _configure_cloudinary()
        import cloudinary.uploader
        result = cloudinary.uploader.upload(
            file_storage.stream,
            folder=folder,
            public_id=unique_name,
            resource_type="image",
            type=cld_type,
            overwrite=False,
        )
        if category == "payment":
            public_id = result.get("public_id") or f"{folder}/{unique_name}"
            fmt = result.get("format") or ext
            return f"cld_private:{public_id}.{fmt}"
        return result["secure_url"]

    filename = f"{unique_name}.{ext}"
    os.makedirs(local_dir, exist_ok=True)
    target_path = os.path.join(local_dir, filename)
    file_storage.save(target_path)
    if category == "product":
        return f"products/{filename}"
    return filename


def delete_uploaded_asset(stored_ref, category):
    """Best-effort cleanup if a DB commit rolls back after storing an upload."""
    if not stored_ref:
        return
    try:
        if stored_ref.startswith("cld_private:"):
            if is_cloudinary_configured():
                _configure_cloudinary()
                import cloudinary.uploader
                raw_id = stored_ref[len("cld_private:"):]
                public_id = raw_id.rsplit(".", 1)[0] if "." in raw_id else raw_id
                cloudinary.uploader.destroy(public_id, resource_type="image", type="private")
            return
        if stored_ref.startswith("http://") or stored_ref.startswith("https://"):
            return
        if category == "payment":
            candidate = os.path.join(PAYMENT_UPLOAD_FOLDER, os.path.basename(stored_ref))
            if os.path.exists(candidate):
                os.remove(candidate)
    except Exception:
        pass


@app.before_request
def protect_private_static_paths():
    """Blocks direct unauthenticated static HTTP access to legacy payment screenshots."""
    if request.path.startswith("/static/uploads/payments/"):
        abort(403)


def is_allowed_image(filename):
    if filename and "." in filename:
        ext = filename.rsplit(".", 1)[1].lower()
        return ext in ALLOWED_IMAGE_EXTENSIONS
    return False


def is_valid_http_url(url):
    """Validates that a URL is a well-formed HTTP or HTTPS URL with a valid network host."""
    if not url:
        return False
    cleaned = str(url).strip()
    if any(ch.isspace() for ch in cleaned):
        return False
    parsed = urlparse(cleaned)
    return parsed.scheme in ("http", "https") and bool(parsed.netloc) and ("." in parsed.netloc or parsed.hostname == "localhost")


CUSTOMER_SAFE_FULFILLMENT_LABELS = {
    "Not Ordered": "Order Received",
    "Ordered on Meesho": "Preparing Order",
    "Shipped": "Shipped",
    "Out for Delivery": "Out for Delivery",
    "Delivered": "Delivered",
    "Partially Shipped": "Partially Shipped",
    "Partially Delivered": "Partially Delivered",
    "Cancelled": "Cancelled",
    "Return Requested": "Return Requested",
    "Returned": "Returned",
}


def get_customer_safe_fulfillment_label(status):
    return CUSTOMER_SAFE_FULFILLMENT_LABELS.get(status, "Processing")


def is_valid_image_upload(file_storage):
    """Validates both file extension and binary magic-byte header for uploaded images."""
    if not file_storage or not file_storage.filename or not is_allowed_image(file_storage.filename):
        return False

    ext = file_storage.filename.rsplit(".", 1)[1].lower()
    stream = file_storage.stream
    try:
        pos = stream.tell()
    except Exception:
        pos = 0

    try:
        stream.seek(0)
        header = stream.read(16)
    finally:
        try:
            stream.seek(pos)
        except Exception:
            pass

    if not header:
        return False

    if ext == "png":
        return header.startswith(b"\x89PNG\r\n\x1a\n")
    if ext in ("jpg", "jpeg"):
        return header.startswith(b"\xff\xd8\xff")
    if ext == "webp":
        return len(header) >= 12 and header[:4] == b"RIFF" and header[8:12] == b"WEBP"
    return False


def product_image_url(image_value):
    """Resolves local static image filenames and external HTTP/HTTPS product image URLs."""
    if not image_value or not str(image_value).strip():
        return url_for("static", filename="images/laptop.jpg")
    val = str(image_value).strip()
    if val.startswith("http://") or val.startswith("https://") or val.startswith("/"):
        return val
    return url_for("static", filename=f"images/{val}")


def qr_image_url(qr_value):
    """Resolves local uploaded QR filenames and external/Cloudinary HTTPS QR URLs."""
    if not qr_value:
        return ""
    val = str(qr_value).strip()
    if val.startswith("http://") or val.startswith("https://") or val.startswith("/"):
        return val
    return url_for("static", filename=f"uploads/qr/{val}")


app.jinja_env.globals["product_image_url"] = product_image_url
app.jinja_env.globals["qr_image_url"] = qr_image_url

db = SQLAlchemy(app)
migrate = Migrate(app, db, render_as_batch=True)


def configure_test_database(target_app=app, target_db=db, uri="sqlite:///:memory:"):
    """Isolates testing to an in-memory SQLite database so instance/zachify.db is never modified during test runs."""
    from sqlalchemy import create_engine
    from sqlalchemy.pool import StaticPool

    target_app.config["TESTING"] = True
    target_app.config["WTF_CSRF_ENABLED"] = False
    target_app.config["SESSION_COOKIE_SECURE"] = False
    target_app.config["SQLALCHEMY_DATABASE_URI"] = uri
    target_app.config.pop("SQLALCHEMY_ENGINE_OPTIONS", None)
    clear_login_rate_limits()

    engine = create_engine(
        uri,
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    if "sqlalchemy" in target_app.extensions:
        target_app.extensions["sqlalchemy"]._app_engines[target_app] = {None: engine}
    return engine


DEFAULT_ADMIN_EMAILS = {
    e.strip().lower()
    for e in os.environ.get("DEFAULT_ADMIN_EMAILS", "").split(",")
    if e.strip()
}

MIN_PASSWORD_LENGTH = 8
EMAIL_REGEX = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def normalize_email(raw_email):
    return (raw_email or "").strip().lower()


def is_valid_email(email):
    cleaned = normalize_email(email)
    return bool(cleaned and len(cleaned) <= 120 and EMAIL_REGEX.match(cleaned))


def validate_password_strength(password):
    if not password or len(password) < MIN_PASSWORD_LENGTH:
        return f"Password must be at least {MIN_PASSWORD_LENGTH} characters long."
    return None


def verify_user_password(user, candidate_password):
    """Verifies candidate_password against stored password hash (and upgrades legacy plaintext matches)."""
    if not user or not candidate_password:
        return False
    try:
        if check_password_hash(user.password, candidate_password) or check_password_hash(
            user.password, candidate_password.strip()
        ):
            return True
    except Exception:
        pass
    if user.password == candidate_password or user.password == candidate_password.strip():
        user.password = generate_password_hash(candidate_password)
        db.session.commit()
        return True
    return False


def get_protected_admin_emails():
    """Returns configured system admin emails protected from accidental demotion."""
    protected = {e.strip().lower() for e in DEFAULT_ADMIN_EMAILS if e and e.strip()}
    for env_key in ("DEFAULT_ADMIN_EMAILS", "ADMIN_EMAIL"):
        raw = os.environ.get(env_key, "")
        for item in raw.split(","):
            cleaned = item.strip().lower()
            if cleaned:
                protected.add(cleaned)
    return protected


app.jinja_env.globals["get_protected_admin_emails"] = get_protected_admin_emails


LOGIN_RATE_LIMIT_WINDOW_SECONDS = int(os.environ.get("LOGIN_RATE_LIMIT_WINDOW_SECONDS", "300"))
LOGIN_RATE_LIMIT_MAX_ATTEMPTS = int(os.environ.get("LOGIN_RATE_LIMIT_MAX_ATTEMPTS", "5"))
LOGIN_IP_RATE_LIMIT_MAX_ATTEMPTS = int(os.environ.get("LOGIN_IP_RATE_LIMIT_MAX_ATTEMPTS", "15"))

_login_attempts_lock = Lock()
_login_failed_by_key = {}
_login_failed_by_ip = {}


def clear_login_rate_limits():
    """Clears in-memory failed login attempt buckets (for isolated test runs)."""
    with _login_attempts_lock:
        _login_failed_by_key.clear()
        _login_failed_by_ip.clear()


def _prune_attempts(bucket, cutoff):
    while bucket and bucket[0] < cutoff:
        bucket.popleft()


def _get_login_client_ip():
    return (request.remote_addr or "unknown").strip()


def is_login_rate_limited(identifier):
    """Returns True when failed login attempts exceed per-account or per-IP limits."""
    now = time.monotonic()
    cutoff = now - LOGIN_RATE_LIMIT_WINDOW_SECONDS
    client_ip = _get_login_client_ip()
    key = (client_ip, (identifier or "").strip().lower())

    with _login_attempts_lock:
        acct_bucket = _login_failed_by_key.get(key)
        if acct_bucket is not None:
            _prune_attempts(acct_bucket, cutoff)
            if not acct_bucket:
                _login_failed_by_key.pop(key, None)
            elif len(acct_bucket) >= LOGIN_RATE_LIMIT_MAX_ATTEMPTS:
                return True

        ip_bucket = _login_failed_by_ip.get(client_ip)
        if ip_bucket is not None:
            _prune_attempts(ip_bucket, cutoff)
            if not ip_bucket:
                _login_failed_by_ip.pop(client_ip, None)
            elif len(ip_bucket) >= LOGIN_IP_RATE_LIMIT_MAX_ATTEMPTS:
                return True

    return False


def record_failed_login_attempt(identifier):
    """Records a failed login timestamp without storing plaintext passwords."""
    now = time.monotonic()
    cutoff = now - LOGIN_RATE_LIMIT_WINDOW_SECONDS
    client_ip = _get_login_client_ip()
    key = (client_ip, (identifier or "").strip().lower())

    with _login_attempts_lock:
        if len(_login_failed_by_key) > 5000:
            _login_failed_by_key.clear()
        if len(_login_failed_by_ip) > 5000:
            _login_failed_by_ip.clear()

        acct_bucket = _login_failed_by_key.setdefault(key, deque())
        _prune_attempts(acct_bucket, cutoff)
        acct_bucket.append(now)

        ip_bucket = _login_failed_by_ip.setdefault(client_ip, deque())
        _prune_attempts(ip_bucket, cutoff)
        ip_bucket.append(now)


def reset_login_attempts(identifier):
    """Clears per-account failed login counters after valid authentication."""
    client_ip = _get_login_client_ip()
    key = (client_ip, (identifier or "").strip().lower())
    with _login_attempts_lock:
        _login_failed_by_key.pop(key, None)


CONTENT_SECURITY_POLICY = (
    "default-src 'self'; "
    "base-uri 'self'; "
    "form-action 'self'; "
    "frame-ancestors 'none'; "
    "img-src 'self' http: https: data: blob:; "
    "font-src 'self' https://fonts.gstatic.com data:; "
    "style-src 'self' 'unsafe-inline' https://fonts.googleapis.com; "
    "script-src 'self' 'unsafe-inline'; "
    "connect-src 'self'"
)


@app.after_request
def apply_security_headers(response):
    """Applies defensive HTTP security headers without breaking storefront assets or Cloudinary."""
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "DENY")
    response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
    response.headers.setdefault("Content-Security-Policy", CONTENT_SECURITY_POLICY)
    return response


def ensure_default_admins(raise_on_error=False):
    """Bootstraps an initial admin only when explicitly configured via env vars, without resetting existing credentials."""
    admin_email = os.environ.get("ADMIN_EMAIL", "").strip()
    admin_password = os.environ.get("ADMIN_PASSWORD", "")
    admin_username = os.environ.get("ADMIN_USERNAME", "").strip()

    if bool(admin_email) != bool(admin_password):
        msg = "Both ADMIN_EMAIL and ADMIN_PASSWORD must be configured together."
        if raise_on_error:
            raise RuntimeError(msg)
        print(f"Admin sync notice: {msg}")
        return False

    try:
        updated = False
        if admin_email and admin_password:
            user = User.query.filter(User.email.ilike(admin_email)).first()
            if not user:
                uname = admin_username or admin_email.split("@")[0]
                user = User(
                    username=uname,
                    email=admin_email,
                    password=generate_password_hash(admin_password),
                    is_admin=True,
                )
                db.session.add(user)
                updated = True
            elif not user.is_admin:
                user.is_admin = True
                updated = True

        if updated:
            db.session.commit()
        return True
    except Exception as e:
        db.session.rollback()
        if raise_on_error:
            raise
        print(f"Admin sync notice: {e}")
        return False



def get_current_user():
    user = None
    user_id = session.get("user_id")
    if user_id:
        user = User.query.get(user_id)
    else:
        username = session.get("username")
        if username:
            user = User.query.filter_by(username=username).first()

    return user


def admin_required(f):
    @wraps(f)
    def decorated_function(*args, **kwargs):
        current_user = get_current_user()
        if not current_user:
            flash("Please login to access the admin area.", "danger")
            return redirect(url_for("login"))
        if not bool(current_user.is_admin):
            abort(403)
        return f(*args, **kwargs)
    return decorated_function


def migrate_sqlite_schema():
    """Safely adds missing columns and tables to legacy local SQLite databases (skipped on PostgreSQL or Alembic-managed DBs)."""
    try:
        if db.engine.dialect.name != "sqlite":
            return
        inspector = inspect(db.engine)
        table_names = inspector.get_table_names()
        if not table_names or "alembic_version" in table_names:
            return
        with db.engine.connect() as conn:
            if "user" in table_names:
                columns = [col["name"] for col in inspector.get_columns("user")]
                if "is_admin" not in columns:
                    conn.execute(text("ALTER TABLE user ADD COLUMN is_admin BOOLEAN NOT NULL DEFAULT 0;"))

            if "order" in table_names:
                order_columns = [col["name"] for col in inspector.get_columns("order")]
                order_fields_to_add = [
                    ("shipping_full_name", "VARCHAR(120)"),
                    ("shipping_email", "VARCHAR(120)"),
                    ("shipping_phone", "VARCHAR(30)"),
                    ("shipping_address", "VARCHAR(300)"),
                    ("shipping_city", "VARCHAR(100)"),
                    ("shipping_state", "VARCHAR(100)"),
                    ("shipping_pin", "VARCHAR(20)"),
                    ("payment_method", "VARCHAR(50) DEFAULT 'Cash on Delivery'"),
                    ("payment_status", "VARCHAR(50) DEFAULT 'Pending'"),
                    ("payment_reference", "VARCHAR(100)"),
                    ("payment_screenshot", "VARCHAR(255)"),
                    ("payment_verified_at", "DATETIME"),
                    ("payment_notes", "TEXT"),
                ]
                for col_name, col_type in order_fields_to_add:
                    if col_name not in order_columns:
                        conn.execute(text(f'ALTER TABLE "order" ADD COLUMN {col_name} {col_type};'))
                # Ensure existing records have payment_status set to Pending
                conn.execute(text('UPDATE "order" SET payment_status = \'Pending\' WHERE payment_status IS NULL;'))

            if "product" in table_names:
                product_columns = [col["name"] for col in inspector.get_columns("product")]
                if "stock" not in product_columns:
                    conn.execute(text("ALTER TABLE product ADD COLUMN stock INTEGER DEFAULT 0;"))
                if "source_platform" not in product_columns:
                    conn.execute(text("ALTER TABLE product ADD COLUMN source_platform VARCHAR(100) DEFAULT 'Meesho';"))
                if "source_product_url" not in product_columns:
                    conn.execute(text("ALTER TABLE product ADD COLUMN source_product_url VARCHAR(500);"))
                if "source_price" not in product_columns:
                    conn.execute(text("ALTER TABLE product ADD COLUMN source_price FLOAT;"))
                if "is_active" not in product_columns:
                    conn.execute(text("ALTER TABLE product ADD COLUMN is_active BOOLEAN NOT NULL DEFAULT 1;"))
                # Ensure existing records have is_active set to 1
                conn.execute(text("UPDATE product SET is_active = 1 WHERE is_active IS NULL;"))

            if "payment_setting" in table_names:
                payment_setting_columns = [col["name"] for col in inspector.get_columns("payment_setting")]
                if "whatsapp_number" not in payment_setting_columns:
                    conn.execute(text("ALTER TABLE payment_setting ADD COLUMN whatsapp_number VARCHAR(30) DEFAULT '';"))

            conn.commit()

        if "review" not in table_names:
            Review.__table__.create(db.engine, checkfirst=True)

        if "payment_setting" not in table_names:
            PaymentSetting.__table__.create(db.engine, checkfirst=True)

        if "order_fulfillment" not in table_names:
            OrderFulfillment.__table__.create(db.engine, checkfirst=True)

        PaymentSetting.get_settings()
        ensure_default_admins()
    except Exception as e:
        print(f"Migration notice: {e}")



def get_user_wishlist_ids(user):
    if not user:
        return []
    return [
        item.product_id
        for item in Wishlist.query.join(Product, Wishlist.product_id == Product.id)
        .filter(Wishlist.user_id == user.id, Product.is_active == True)
        .all()
    ]


@app.context_processor
def cart_count():
    current_user = get_current_user()
    try:
        cart = get_effective_cart(current_user)
    except Exception:
        cart = _normalize_cart_dict(session.get("cart", {}))

    total_quantity = sum(cart.values())
    wishlist_count = 0
    if current_user:
        wishlist_count = (
            Wishlist.query.join(Product, Wishlist.product_id == Product.id)
            .filter(Wishlist.user_id == current_user.id, Product.is_active == True)
            .count()
        )

    whatsapp_number = ""
    try:
        settings = PaymentSetting.get_settings()
        whatsapp_number = settings.whatsapp_number or ""
    except Exception:
        pass

    asset_version = "1"
    try:
        css_file = os.path.join(app.static_folder, "css", "style.css")
        if os.path.exists(css_file):
            asset_version = str(int(os.path.getmtime(css_file)))
    except Exception:
        pass

    return {
        "cart_count": total_quantity,
        "wishlist_count": wishlist_count,
        "current_user": current_user,
        "whatsapp_number": whatsapp_number,
        "build_whatsapp_url": build_whatsapp_url,
        "normalize_whatsapp_number": normalize_whatsapp_number,
        "product_image_url": product_image_url,
        "asset_version": asset_version,
    }


class User(db.Model):
    id = db.Column(db.Integer, primary_key=True)

    username = db.Column(db.String(100), nullable=False)

    email = db.Column(db.String(120), unique=True, nullable=False)

    password = db.Column(db.String(200), nullable=False)
    is_admin = db.Column(db.Boolean, default=False, nullable=False)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)

    wishlists = db.relationship("Wishlist", backref="user", lazy=True, cascade="all, delete-orphan")
    orders = db.relationship("Order", backref="user", lazy=True, cascade="all, delete-orphan")
    reviews = db.relationship("Review", backref="user", lazy=True, cascade="all, delete-orphan")


class Product(db.Model):

    id = db.Column(db.Integer, primary_key=True)

    name = db.Column(db.String(500), nullable=False)

    price = db.Column(db.Float, nullable=False)

    image = db.Column(db.String(500), nullable=False)

    category = db.Column(db.String(100), nullable=False)

    description = db.Column(db.Text, nullable=False)

    stock = db.Column(db.Integer, default=0)

    # Meesho / Reselling Source Fields
    source_platform = db.Column(db.String(100), nullable=True, default="Meesho")
    source_product_url = db.Column(db.Text, nullable=True)
    source_price = db.Column(db.Float, nullable=True)
    is_active = db.Column(db.Boolean, default=True, nullable=False)

    wishlists = db.relationship("Wishlist", backref="product", lazy=True, cascade="all, delete-orphan")
    reviews = db.relationship("Review", backref="product", lazy=True, cascade="all, delete-orphan")

    @property
    def estimated_profit(self):
        """Estimated Gross Profit: Selling Price - Source Price"""
        if self.price is not None and self.source_price is not None:
            return round(self.price - self.source_price, 2)
        return None

    @property
    def profit_margin(self):
        """Estimated Profit Margin %: ((Selling Price - Source Price) / Selling Price) * 100"""
        if self.price is not None and self.price > 0 and self.source_price is not None:
            return round(((self.price - self.source_price) / self.price) * 100, 1)
        return None

    @property
    def average_rating(self):
        if self.reviews and len(self.reviews) > 0:
            return round(sum(r.rating for r in self.reviews) / len(self.reviews), 1)
        return 0.0

    @property
    def review_count(self):
        return len(self.reviews) if self.reviews else 0

    @property
    def is_in_stock(self):
        return self.stock > 0


class Wishlist(db.Model):
    __tablename__ = "wishlist"

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False)
    product_id = db.Column(db.Integer, db.ForeignKey("product.id"), nullable=False)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)

    __table_args__ = (
        db.UniqueConstraint("user_id", "product_id", name="uq_wishlist_user_product"),
    )


class CartItem(db.Model):
    __tablename__ = "cart_item"

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False, index=True)
    product_id = db.Column(db.Integer, db.ForeignKey("product.id"), nullable=False, index=True)
    quantity = db.Column(db.Integer, nullable=False, default=1)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    updated_at = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    user = db.relationship(
        "User",
        backref=db.backref("cart_items", lazy=True, cascade="all, delete-orphan"),
        lazy=True,
    )
    product = db.relationship("Product", lazy=True)

    __table_args__ = (
        db.UniqueConstraint("user_id", "product_id", name="uq_cart_user_product"),
    )


class Review(db.Model):
    __tablename__ = "review"

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False)
    product_id = db.Column(db.Integer, db.ForeignKey("product.id"), nullable=False)
    rating = db.Column(db.Integer, nullable=False)
    comment = db.Column(db.Text, nullable=False)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    updated_at = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    __table_args__ = (
        db.UniqueConstraint("user_id", "product_id", name="uq_user_product_review"),
    )


def normalize_whatsapp_number(raw_number):
    """Normalizes phone numbers to standard international digits without + or formatting.
    For standard 10-digit Indian numbers, adds country code '91'.
    Handles formats like:
      - 9876543210 -> 919876543210
      - +91 9876543210 -> 919876543210
      - 919876543210 -> 919876543210
      - 09876543210 -> 919876543210
      - international: +1 415 555 2671 -> 14155552671
    Returns empty string if input is empty, null, or invalid.
    """
    if not raw_number:
        return ""
    digits = re.sub(r"\D", "", str(raw_number).strip())
    if not digits:
        return ""
    if len(digits) == 10:
        return "91" + digits
    if len(digits) == 11 and digits.startswith("0"):
        return "91" + digits[1:]
    if len(digits) == 12 and digits.startswith("91"):
        return digits
    if 10 <= len(digits) <= 15:
        return digits
    return ""


class PaymentSetting(db.Model):
    __tablename__ = "payment_setting"

    id = db.Column(db.Integer, primary_key=True)
    upi_id = db.Column(db.String(120), nullable=True, default="zachify@upi")
    upi_qr_image = db.Column(db.String(255), nullable=True, default="")
    upi_instructions = db.Column(
        db.Text,
        nullable=True,
        default=(
            "1. Scan the QR code using any UPI app (GPay, PhonePe, Paytm, BHIM, etc.).\n"
            "2. Pay the exact grand total shown for your order.\n"
            "3. Enter the UPI Transaction ID / UTR and upload your payment screenshot below."
        ),
    )
    is_upi_enabled = db.Column(db.Boolean, default=True, nullable=False)
    is_cod_enabled = db.Column(db.Boolean, default=True, nullable=False)
    whatsapp_number = db.Column(db.String(30), nullable=True, default="")

    @property
    def whatsapp_digits(self):
        """Returns clean digits without formatting, suitable for wa.me links."""
        return normalize_whatsapp_number(self.whatsapp_number)

    @classmethod
    def get_settings(cls):
        settings = cls.query.get(1)
        if not settings:
            settings = cls(
                id=1,
                upi_id="zachify@upi",
                upi_qr_image="",
                upi_instructions=(
                    "1. Scan the QR code using any UPI app (GPay, PhonePe, Paytm, BHIM, etc.).\n"
                    "2. Pay the exact grand total shown for your order.\n"
                    "3. Enter the UPI Transaction ID / UTR and upload your payment screenshot below."
                ),
                is_upi_enabled=True,
                is_cod_enabled=True,
                whatsapp_number="",
            )
            db.session.add(settings)
            try:
                db.session.commit()
            except Exception:
                db.session.rollback()
        return settings


def build_whatsapp_url(message="", phone_number=None):
    """Builds a standardized WhatsApp URL in the format:
    https://wa.me/<normalized_number>?text=<encoded_message>

    1. Reads configured WhatsApp number from PaymentSetting if phone_number is not provided.
    2. Safely handles empty/null/unconfigured numbers by returning None.
    3. Normalizes phone numbers (10-digit Indian, +91, 91, international).
    4. Safely URL-encodes the message (preserving special characters like #, &, ?, emojis, etc.).
    5. Returns None if no WhatsApp number is configured or valid.
    """
    if phone_number is None:
        try:
            settings = PaymentSetting.get_settings()
            phone_number = settings.whatsapp_number if settings else ""
        except Exception:
            phone_number = ""

    clean_number = normalize_whatsapp_number(phone_number)
    if not clean_number:
        return None

    if message is not None and str(message).strip():
        encoded_message = quote(str(message).strip())
        return f"https://wa.me/{clean_number}?text={encoded_message}"
    return f"https://wa.me/{clean_number}"


app.jinja_env.globals["build_whatsapp_url"] = build_whatsapp_url
app.jinja_env.globals["normalize_whatsapp_number"] = normalize_whatsapp_number


class Order(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False)
    order_number = db.Column(db.String(50), unique=True, nullable=False)
    status = db.Column(db.String(50), nullable=False, default="Pending")
    total_amount = db.Column(db.Float, nullable=False, default=0.0)

    # Shipping details
    shipping_full_name = db.Column(db.String(120), nullable=True)
    shipping_email = db.Column(db.String(120), nullable=True)
    shipping_phone = db.Column(db.String(30), nullable=True)
    shipping_address = db.Column(db.String(300), nullable=True)
    shipping_city = db.Column(db.String(100), nullable=True)
    shipping_state = db.Column(db.String(100), nullable=True)
    shipping_pin = db.Column(db.String(20), nullable=True)

    # Payment details
    payment_method = db.Column(db.String(50), nullable=True, default="Cash on Delivery")
    payment_status = db.Column(db.String(50), nullable=False, default="Pending")
    payment_reference = db.Column(db.String(100), nullable=True)
    payment_screenshot = db.Column(db.String(255), nullable=True)
    payment_verified_at = db.Column(db.DateTime, nullable=True)
    payment_notes = db.Column(db.Text, nullable=True)

    created_at = db.Column(db.DateTime, default=datetime.utcnow)

    items = db.relationship("OrderItem", backref="order", lazy=True, cascade="all, delete-orphan")
    fulfillments = db.relationship("OrderFulfillment", backref="order", lazy=True, cascade="all, delete-orphan")

    @property
    def is_cod(self):
        return (self.payment_method or "").strip().lower() in ("cod", "cash on delivery")

    @property
    def customer_fulfillment_label(self):
        return get_customer_safe_fulfillment_label(self.effective_fulfillment_status)

    @property
    def effective_fulfillment_status(self):
        """
        Computes overall fulfillment status across all fulfillments for this order.
        Supports partially shipped and partially delivered states across multi-item orders.
        """
        if not self.fulfillments:
            return "Not Ordered"

        statuses = [f.fulfillment_status for f in self.fulfillments]
        non_cancelled = [s for s in statuses if s != "Cancelled"]

        if not non_cancelled:
            return "Cancelled"
        if all(s == "Delivered" for s in non_cancelled):
            return "Delivered"
        if all(s == "Returned" for s in non_cancelled):
            return "Returned"
        if any(s == "Return Requested" for s in non_cancelled):
            return "Return Requested"
        if any(s == "Returned" for s in non_cancelled):
            return "Returned"

        unshipped = {"Not Ordered", "Ordered on Meesho"}
        shipped_or_beyond = {"Shipped", "Out for Delivery", "Delivered"}
        has_shipped_or_beyond = any(s in shipped_or_beyond for s in non_cancelled)
        has_unshipped = any(s in unshipped for s in non_cancelled)

        if has_shipped_or_beyond and has_unshipped:
            if any(s == "Delivered" for s in non_cancelled):
                return "Partially Delivered"
            return "Partially Shipped"

        if has_shipped_or_beyond:
            if any(s == "Out for Delivery" for s in non_cancelled):
                return "Out for Delivery"
            if any(s == "Shipped" for s in non_cancelled):
                return "Shipped"

        if any(s == "Ordered on Meesho" for s in non_cancelled):
            return "Ordered on Meesho"

        return "Not Ordered"

    @property
    def is_ready_to_fulfill(self):
        """
        Order is Ready to Fulfill when not cancelled, fulfillment is Not Ordered,
        and either payment is Paid or it is an eligible non-failed COD order.
        """
        if self.status == "Cancelled" or self.effective_fulfillment_status != "Not Ordered":
            return False
        if self.payment_status == "Paid":
            return True
        if self.is_cod and self.payment_status == "Pending":
            return True
        return False

    @property
    def customer_shipments(self):
        """Returns customer-safe shipment & tracking summaries for every fulfillment item (no supplier leaks)."""
        shipments = []
        ordered_fulfillments = sorted(self.fulfillments or [], key=lambda f: (f.order_item_id or 0, f.id or 0))
        for idx, f in enumerate(ordered_fulfillments, start=1):
            shipments.append({
                "index": idx,
                "product_name": f.product_name or (f.order_item.product_name if f.order_item else f"Item {idx}"),
                "quantity": f.order_item.quantity if f.order_item else 1,
                "status": get_customer_safe_fulfillment_label(f.fulfillment_status),
                "raw_status": f.fulfillment_status,
                "courier_name": f.courier_name,
                "tracking_number": f.tracking_number,
                "tracking_url": f.tracking_url if is_valid_http_url(f.tracking_url) else None,
                "has_tracking": bool(f.courier_name or f.tracking_number or is_valid_http_url(f.tracking_url)),
                "shipped_at": f.shipped_at,
                "delivered_at": f.delivered_at,
            })
        return shipments

    @property
    def primary_tracking_info(self):
        """Returns tracking info (courier, tracking_number, tracking_url) if any fulfillment has it."""
        for f in self.fulfillments:
            if f.tracking_number or f.tracking_url or f.courier_name:
                return {
                    "courier_name": f.courier_name,
                    "tracking_number": f.tracking_number,
                    "tracking_url": f.tracking_url if is_valid_http_url(f.tracking_url) else None,
                    "status": get_customer_safe_fulfillment_label(f.fulfillment_status),
                }
        return None


class OrderItem(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    order_id = db.Column(db.Integer, db.ForeignKey("order.id"), nullable=False)
    product_id = db.Column(db.Integer, db.ForeignKey("product.id"), nullable=True)
    product_name = db.Column(db.String(500), nullable=False)
    product_image = db.Column(db.String(500), nullable=False)
    quantity = db.Column(db.Integer, nullable=False, default=1)
    unit_price = db.Column(db.Float, nullable=False, default=0.0)
    total_price = db.Column(db.Float, nullable=False, default=0.0)

    @property
    def product(self):
        if self.product_id:
            return db.session.get(Product, self.product_id)
        return None


class OrderFulfillment(db.Model):
    __tablename__ = "order_fulfillment"

    id = db.Column(db.Integer, primary_key=True)
    order_id = db.Column(db.Integer, db.ForeignKey("order.id"), nullable=False, index=True)
    order_item_id = db.Column(db.Integer, db.ForeignKey("order_item.id"), nullable=True, index=True)

    # Historical snapshot of product and source info
    product_name = db.Column(db.String(500), nullable=True)
    supplier = db.Column(db.String(100), nullable=False, default="Meesho")
    supplier_product_url = db.Column(db.Text, nullable=True)
    supplier_unit_cost = db.Column(db.Float, nullable=True)

    # Fulfillment & Tracking info
    supplier_order_id = db.Column(db.String(120), nullable=True)
    courier_name = db.Column(db.String(100), nullable=True)
    tracking_number = db.Column(db.String(100), nullable=True)
    tracking_url = db.Column(db.String(500), nullable=True)
    fulfillment_status = db.Column(db.String(50), nullable=False, default="Not Ordered")
    fulfillment_notes = db.Column(db.Text, nullable=True)

    ordered_at = db.Column(db.DateTime, nullable=True)
    shipped_at = db.Column(db.DateTime, nullable=True)
    delivered_at = db.Column(db.DateTime, nullable=True)

    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    updated_at = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    # Relationship to OrderItem
    order_item = db.relationship("OrderItem", backref=db.backref("fulfillment", uselist=False), lazy=True)

    @property
    def gross_profit(self):
        """Gross Product Profit = (Selling Price - Supplier Unit Cost) * Quantity"""
        if self.supplier_unit_cost is not None and self.order_item:
            selling_price = self.order_item.unit_price or 0.0
            qty = self.order_item.quantity or 1
            return round((selling_price - self.supplier_unit_cost) * qty, 2)
        return None


def ensure_order_fulfillments(order):
    """Ensures each item in the order has an associated OrderFulfillment record without duplicates."""
    created = False
    for item in order.items:
        existing = OrderFulfillment.query.filter_by(order_item_id=item.id).first()
        if not item.fulfillment and not existing:
            # Snapshot product information if catalog product is available
            source_url = None
            source_cost = None
            supplier_name = "Meesho"
            if item.product_id:
                prod = db.session.get(Product, item.product_id)
                if prod:
                    source_url = prod.source_product_url
                    source_cost = prod.source_price
                    supplier_name = prod.source_platform or "Meesho"

            fulfillment = OrderFulfillment(
                order_id=order.id,
                order_item_id=item.id,
                product_name=item.product_name,
                supplier=supplier_name,
                supplier_product_url=source_url,
                supplier_unit_cost=source_cost,
                fulfillment_status="Not Ordered",
            )
            db.session.add(fulfillment)
            created = True
    if created:
        db.session.commit()
    return order.fulfillments


def seed_default_products():
    Product.query.filter(Product.name.ilike("%test laptop%")).delete(synchronize_session=False)
    db.session.commit()

    if Product.query.count() == 0:
        products = [
            Product(
                name="dell inspiron(2026 edition)",
                price=55000.00,
                image="laptop.jpg",
                category="electronics",
                description="Intel Core i5 Laptop with 16GB RAM",
                stock=10,
                source_platform="Meesho",
                source_product_url="https://www.meesho.com/s/p/dell-inspiron-laptop",
                source_price=48000.00,
                is_active=True,
            ),
            Product(
                name="iphone 15 pro",
                price=66000.00,
                image="iphone.jpg",
                category="electronics",
                description="unused condition",
                stock=4,
                source_platform="Meesho",
                source_product_url="https://www.meesho.com/s/p/iphone-15-pro",
                source_price=58000.00,
                is_active=True,
            ),
            Product(
                name="converse",
                price=2999.00,
                image="shoe.jpg",
                category="fashion",
                description="premium quality shoe",
                stock=2,
                source_platform="Meesho",
                source_product_url="https://www.meesho.com/s/p/converse-sneakers",
                source_price=1899.00,
                is_active=True,
            ),
            Product(
                name="Sony WH-CH520",
                price=4799.00,
                image="headphone.jpg",
                category="electronics",
                description="lightweight headphone",
                stock=5,
                source_platform="Meesho",
                source_product_url="https://www.meesho.com/s/p/sony-wh-ch520",
                source_price=3499.00,
                is_active=True,
            ),
        ]
        db.session.add_all(products)
        db.session.commit()


with app.app_context():
    try:
        if db.engine.dialect.name == "sqlite":
            migrate_sqlite_schema()
        inspector = inspect(db.engine)
        if inspector.has_table("user"):
            ensure_default_admins()
        if inspector.has_table("payment_setting"):
            PaymentSetting.get_settings()
    except Exception as e:
        db.session.rollback()
        print(f"Auto-sync on load notice: {e}")

@app.route("/dashboard", methods=["GET", "POST"])
def dashboard():
    current_user = get_current_user()
    if not current_user:
        return redirect(url_for("login"))

    if request.method == "POST" and request.form.get("profile_form") == "1":
        new_username = request.form.get("username", "").strip()
        email_submitted = "email" in request.form
        new_email = normalize_email(request.form.get("email", ""))
        new_password = request.form.get("password", "")
        current_password = request.form.get("current_password", "")

        current_email_norm = normalize_email(current_user.email)
        email_changed = bool(email_submitted and new_email != current_email_norm)
        password_changing = bool(new_password.strip())

        if "username" in request.form and not new_username:
            flash("Username cannot be empty.", "danger")
            return redirect(url_for("dashboard"))

        if email_submitted and not is_valid_email(new_email):
            flash("Please enter a valid email address.", "danger")
            return redirect(url_for("dashboard"))

        if email_changed:
            existing_user = User.query.filter(User.email.ilike(new_email), User.id != current_user.id).first()
            if existing_user:
                flash("This email is already registered.", "danger")
                return redirect(url_for("dashboard"))

        if password_changing:
            pwd_error = validate_password_strength(new_password)
            if pwd_error:
                flash(pwd_error, "danger")
                return redirect(url_for("dashboard"))

        if email_changed or password_changing:
            if not current_password:
                flash("Please enter your current password to change your email or password.", "danger")
                return redirect(url_for("dashboard"))
            if not verify_user_password(current_user, current_password):
                flash("Current password is incorrect.", "danger")
                return redirect(url_for("dashboard"))

        if new_username:
            current_user.username = new_username
        if email_changed:
            current_user.email = new_email
        if password_changing:
            current_user.password = generate_password_hash(new_password)

        db.session.commit()
        session["username"] = current_user.username
        flash("Profile updated successfully.", "success")
        return redirect(url_for("dashboard"))

    orders = (
        Order.query.filter_by(user_id=current_user.id)
        .order_by(Order.created_at.desc())
        .all()
    )

    order_items_map = {}
    for order in orders:
        order_items_map[order.id] = (
            OrderItem.query.filter_by(order_id=order.id)
            .order_by(OrderItem.id.asc())
            .all()
        )

    wishlist_count = (
        Wishlist.query.join(Product, Wishlist.product_id == Product.id)
        .filter(Wishlist.user_id == current_user.id, Product.is_active == True)
        .count()
    )
    cart_data = get_effective_cart(current_user)
    cart_count = sum(cart_data.values())
    total_spent = calculate_orders_total_spent(orders)

    return render_template(
        "dashboard.html",
        user=current_user,
        orders=orders,
        order_items_map=order_items_map,
        wishlist_count=wishlist_count,
        cart_count=cart_count,
        total_spent=total_spent,
    )


@app.route("/health")
def health_check():
    """Lightweight health check endpoint for Render monitoring without exposing internal details."""
    try:
        db.session.execute(text("SELECT 1"))
        return jsonify({"status": "ok", "database": "connected"}), 200
    except Exception:
        db.session.rollback()
        return jsonify({"status": "error", "database": "unavailable"}), 503


@app.route("/")
def home():

    products = Product.query.filter_by(is_active=True).all()

    wishlist_ids = get_user_wishlist_ids(get_current_user())
    return render_template("index.html", products=products, wishlist_ids=wishlist_ids)
@app.route("/about")
def about():
    return render_template("about.html")
@app.route("/search")
def search():
    query = request.args.get("q", "").strip() or request.args.get("search", "").strip()
    if not query:
        return redirect(url_for("products"))

    args = dict(request.args)
    if "q" in args:
        args["search"] = args.pop("q")
    return redirect(url_for("products", **args))

@app.route("/search/suggestions")
def search_suggestions():
    query = request.args.get("q", "").strip()

    if not query:
        return jsonify([])

    search_term = f"%{query}%"

    products = Product.query.filter(
        Product.is_active == True,
        or_(
            Product.name.ilike(search_term),
            Product.category.ilike(search_term),
            Product.description.ilike(search_term)
        )
    ).limit(6).all()

    suggestions = []
    for product in products:
        suggestions.append({
            "id": product.id,
            "name": product.name,
            "category": product.category,
            "description": product.description[:80]
        })

    return jsonify(suggestions)


def build_product_query(args):
    """
    Builds a secure, database-side filtered and sorted SQLAlchemy query for products.
    Returns: (query, filter_state, validation_error)
    """
    search_query = args.get("search", args.get("q", "")).strip()
    category_filter = args.get("category", "").strip()
    min_price_raw = args.get("min_price", args.get("price_min", "")).strip()
    max_price_raw = args.get("max_price", args.get("price_max", "")).strip()
    availability_filter = args.get("availability", "all").strip().lower()
    sort_by = args.get("sort", "default").strip().lower()

    # Public catalog displays active products
    query = Product.query.filter(Product.is_active == True)
    validation_error = None
    min_price = None
    max_price = None

    # 1. Search term filter (case-insensitive across name, category, description)
    if search_query:
        search_pattern = f"%{search_query}%"
        query = query.filter(
            or_(
                Product.name.ilike(search_pattern),
                Product.category.ilike(search_pattern),
                Product.description.ilike(search_pattern)
            )
        )

    # 2. Category filter
    if category_filter and category_filter.lower() != "all":
        query = query.filter(Product.category.ilike(category_filter))

    # 3. Price validation & filter
    if min_price_raw != "":
        try:
            val = float(min_price_raw)
            if val < 0:
                validation_error = "Minimum price cannot be negative."
            else:
                min_price = val
        except (ValueError, TypeError):
            validation_error = "Invalid minimum price value."

    if max_price_raw != "":
        try:
            val = float(max_price_raw)
            if val < 0:
                validation_error = "Maximum price cannot be negative."
            else:
                max_price = val
        except (ValueError, TypeError):
            validation_error = "Invalid maximum price value."

    if min_price is not None and max_price is not None:
        if min_price > max_price:
            validation_error = "Minimum price cannot be greater than maximum price."
            query = query.filter(text("1=0"))
        else:
            query = query.filter(Product.price >= min_price, Product.price <= max_price)
    elif min_price is not None and validation_error is None:
        query = query.filter(Product.price >= min_price)
    elif max_price is not None and validation_error is None:
        query = query.filter(Product.price <= max_price)

    # 4. Availability filter
    if availability_filter == "in_stock":
        query = query.filter(Product.stock > 0)
    elif availability_filter == "out_of_stock":
        query = query.filter(Product.stock <= 0)

    # 5. Sorting
    if sort_by in ("price_asc", "price_low_to_high", "price_low"):
        query = query.order_by(Product.price.asc(), Product.id.desc())
    elif sort_by in ("price_desc", "price_high_to_low", "price_high"):
        query = query.order_by(Product.price.desc(), Product.id.desc())
    elif sort_by == "newest":
        query = query.order_by(Product.id.desc())
    elif sort_by in ("rating", "rating_desc", "highest_rated"):
        query = query.outerjoin(Review, Product.id == Review.product_id)\
                     .group_by(Product.id)\
                     .order_by(func.coalesce(func.avg(Review.rating), 0.0).desc(), Product.id.desc())
    else:
        # Default / Featured
        query = query.order_by(Product.id.asc())

    filter_state = {
        "search": search_query,
        "category": category_filter,
        "min_price": min_price_raw,
        "max_price": max_price_raw,
        "availability": availability_filter,
        "sort": sort_by,
    }

    return query, filter_state, validation_error


@app.route("/products")
def products():
    query, filter_state, validation_error = build_product_query(request.args)
    filtered_products = query.all()
    wishlist_ids = get_user_wishlist_ids(get_current_user())

    # Dynamically fetch unique categories present for active products
    categories_raw = (
        db.session.query(Product.category)
        .filter(Product.is_active == True, Product.category.isnot(None), Product.category != "")
        .distinct()
        .order_by(Product.category.asc())
        .all()
    )
    categories = [cat[0] for cat in categories_raw if cat[0]]

    total_active_products = Product.query.filter(Product.is_active == True).count()

    # Response for AJAX filter updates
    if request.headers.get("X-Requested-With") == "XMLHttpRequest":
        return render_template(
            "partials/product_cards.html",
            products=filtered_products,
            wishlist_ids=wishlist_ids,
            validation_error=validation_error,
            total_active_products=total_active_products,
        )

    return render_template(
        "products.html",
        products=filtered_products,
        wishlist_ids=wishlist_ids,
        categories=categories,
        filter_state=filter_state,
        validation_error=validation_error,
        total_active_products=total_active_products,
        total_results=len(filtered_products),
        selected_categories=[filter_state["category"]] if filter_state["category"] else [],
        price_min=float(filter_state["min_price"]) if filter_state["min_price"].replace('.', '', 1).isdigit() else None,
        price_max=float(filter_state["max_price"]) if filter_state["max_price"].replace('.', '', 1).isdigit() else None,
        selected_availability=[filter_state["availability"]] if filter_state["availability"] else [],
        sort_by=filter_state["sort"],
    )

def has_user_purchased_product(user_id, product_id):
    """Verifies whether the customer has placed an order containing the product (excluding cancelled orders)."""
    if not user_id:
        return False
    return (
        OrderItem.query.join(Order, OrderItem.order_id == Order.id)
        .filter(
            Order.user_id == user_id,
            OrderItem.product_id == product_id,
            Order.status != "Cancelled",
        )
        .first()
        is not None
    )


@app.route("/product/<int:id>")
def product_detail(id):
    product = Product.query.get_or_404(id)
    current_user = get_current_user()

    # Hide inactive products from regular customers (admins can still preview them)
    if not product.is_active and (not current_user or not bool(current_user.is_admin)):
        abort(404)

    reviews = Review.query.filter_by(product_id=id).order_by(Review.created_at.desc()).all()
    has_purchased = has_user_purchased_product(current_user.id, id) if current_user else False
    user_review = Review.query.filter_by(user_id=current_user.id, product_id=id).first() if current_user else None

    # Calculate rating breakdown for 1 to 5 stars
    rating_counts = {1: 0, 2: 0, 3: 0, 4: 0, 5: 0}
    for r in reviews:
        if r.rating in rating_counts:
            rating_counts[r.rating] += 1
    total_reviews = len(reviews)
    rating_percentages = {}
    for star in range(1, 6):
        rating_percentages[star] = round((rating_counts[star] / total_reviews * 100), 1) if total_reviews > 0 else 0

    return render_template(
        "product_details.html",
        product=product,
        reviews=reviews,
        average_rating=product.average_rating,
        review_count=total_reviews,
        has_purchased=has_purchased,
        user_review=user_review,
        rating_counts=rating_counts,
        rating_percentages=rating_percentages,
    )


@app.route("/product/<int:product_id>/review", methods=["POST"])
def add_product_review(product_id):
    current_user = get_current_user()
    if not current_user:
        flash("Please login to write a review.", "danger")
        return redirect(url_for("login"))

    product = Product.query.get_or_404(product_id)

    # 1. Verify purchase
    if not has_user_purchased_product(current_user.id, product_id):
        flash("You can only review products you have purchased.", "warning")
        return redirect(url_for("product_detail", id=product_id))

    # 2. Check for duplicate review (1 review per product per customer)
    existing_review = Review.query.filter_by(user_id=current_user.id, product_id=product_id).first()
    if existing_review:
        flash("You have already reviewed this product. You can edit your existing review below.", "info")
        return redirect(url_for("product_detail", id=product_id))

    # 3. Validate Rating (Integer 1 to 5)
    rating_raw = request.form.get("rating", "").strip()
    try:
        rating = int(rating_raw)
        if rating < 1 or rating > 5:
            flash("Rating must be between 1 and 5 stars.", "danger")
            return redirect(url_for("product_detail", id=product_id))
    except (ValueError, TypeError):
        flash("Please select a valid star rating (1–5).", "danger")
        return redirect(url_for("product_detail", id=product_id))

    # 4. Validate Review Text
    comment = request.form.get("comment", "").strip()
    if not comment:
        flash("Review comment cannot be empty.", "danger")
        return redirect(url_for("product_detail", id=product_id))
    if len(comment) < 3:
        flash("Review comment must be at least 3 characters long.", "danger")
        return redirect(url_for("product_detail", id=product_id))
    if len(comment) > 1000:
        flash("Review comment cannot exceed 1,000 characters.", "danger")
        return redirect(url_for("product_detail", id=product_id))

    # 5. Create Review
    new_review = Review(
        user_id=current_user.id,
        product_id=product.id,
        rating=rating,
        comment=comment,
    )
    db.session.add(new_review)
    db.session.commit()

    flash("🎉 Thank you! Your review has been submitted successfully.", "success")
    return redirect(url_for("product_detail", id=product_id))


@app.route("/review/<int:review_id>/edit", methods=["GET", "POST"])
def edit_review(review_id):
    current_user = get_current_user()
    if not current_user:
        flash("Please login to edit your review.", "danger")
        return redirect(url_for("login"))

    review = Review.query.get_or_404(review_id)

    # Ownership check: Customer must own this review
    if review.user_id != current_user.id:
        abort(403)

    product = Product.query.get(review.product_id)

    if request.method == "POST":
        rating_raw = request.form.get("rating", "").strip()
        try:
            rating = int(rating_raw)
            if rating < 1 or rating > 5:
                flash("Rating must be between 1 and 5 stars.", "danger")
                return render_template("edit_review.html", review=review, product=product)
        except (ValueError, TypeError):
            flash("Please select a valid star rating (1–5).", "danger")
            return render_template("edit_review.html", review=review, product=product)

        comment = request.form.get("comment", "").strip()
        if not comment or len(comment) < 3:
            flash("Review comment must be at least 3 characters long.", "danger")
            return render_template("edit_review.html", review=review, product=product)
        if len(comment) > 1000:
            flash("Review comment cannot exceed 1,000 characters.", "danger")
            return render_template("edit_review.html", review=review, product=product)

        review.rating = rating
        review.comment = comment
        review.updated_at = datetime.utcnow()
        db.session.commit()

        flash("Your review has been updated successfully!", "success")
        return redirect(url_for("product_detail", id=review.product_id))

    return render_template("edit_review.html", review=review, product=product)


@app.route("/review/<int:review_id>/delete", methods=["POST"])
def delete_review(review_id):
    current_user = get_current_user()
    if not current_user:
        flash("Please login to manage reviews.", "danger")
        return redirect(url_for("login"))

    review = Review.query.get_or_404(review_id)
    product_id = review.product_id

    # Security check: User must own the review OR be an administrator
    if review.user_id != current_user.id and not bool(current_user.is_admin):
        abort(403)

    db.session.delete(review)
    db.session.commit()

    flash("Review deleted successfully.", "success")
    if current_user.is_admin and request.referrer and "admin/reviews" in request.referrer:
        return redirect(url_for("admin_reviews"))
    return redirect(url_for("product_detail", id=product_id))


@app.route("/admin/reviews")
@admin_required
def admin_reviews():
    search_query = request.args.get("q", "").strip()
    rating_filter = request.args.get("rating", type=int)

    query = Review.query.join(User).join(Product)

    if search_query:
        search_term = f"%{search_query}%"
        query = query.filter(
            or_(
                User.username.ilike(search_term),
                User.email.ilike(search_term),
                Product.name.ilike(search_term),
                Review.comment.ilike(search_term),
            )
        )

    if rating_filter and 1 <= rating_filter <= 5:
        query = query.filter(Review.rating == rating_filter)

    reviews = query.order_by(Review.created_at.desc()).all()

    all_reviews = Review.query.all()
    total_reviews = len(all_reviews)
    avg_rating = round(sum(r.rating for r in all_reviews) / total_reviews, 1) if total_reviews > 0 else 0.0
    five_star_count = sum(1 for r in all_reviews if r.rating == 5)

    return render_template(
        "admin_reviews.html",
        reviews=reviews,
        total_reviews=total_reviews,
        avg_rating=avg_rating,
        five_star_count=five_star_count,
        search_query=search_query,
        selected_rating=rating_filter,
    )

@app.route("/contact")
def contact():
    return render_template("contact.html")

@app.route("/login", methods=["GET", "POST"])
def login():

    if request.method == "POST":

        identifier = request.form.get("email", "").strip()
        password = request.form.get("password", "")

        if is_login_rate_limited(identifier):
            flash("Too many failed login attempts. Please wait a few minutes before trying again.", "danger")
            return render_template("login.html"), 429

        # Allow login by Email OR Username (case-insensitive)
        user = User.query.filter(
            or_(User.email.ilike(identifier), User.username.ilike(identifier))
        ).first()

        is_valid_password = verify_user_password(user, password)

        if user and is_valid_password:
            reset_login_attempts(identifier)
            guest_cart = dict(session.get("cart", {})) if isinstance(session.get("cart"), dict) else {}
            prev_cart_user_id = session.get("cart_user_id")
            session.clear()
            session["username"] = user.username
            session["user_id"] = user.id
            session["_session_nonce"] = secrets.token_hex(16)
            _merge_guest_cart_into_user_cart(user.id, guest_cart, prev_cart_user_id=prev_cart_user_id)
            _sync_session_cart(_get_db_cart_dict(user.id), user_id=user.id)
            flash(f"Welcome back, {user.username}!", "success")
            return redirect(url_for("home"))
        else:
            record_failed_login_attempt(identifier)
            flash("Invalid Email/Username or Password! If you don't have an account yet, please register first.", "danger")
            return render_template("login.html")

    return render_template("login.html")


@app.route("/register", methods=["GET", "POST"])
def register():

    if request.method == "POST":

        username = request.form.get("username", "").strip()
        email = normalize_email(request.form.get("email", ""))
        password = request.form.get("password", "")
        confirm_password = request.form.get("confirm_password", "")
        if not username or not email or not password:
            flash("All registration fields are required.", "danger")
            return redirect(url_for("register"))
        if not is_valid_email(email):
            flash("Please enter a valid email address.", "danger")
            return redirect(url_for("register"))
        pwd_error = validate_password_strength(password)
        if pwd_error:
            flash(pwd_error, "danger")
            return redirect(url_for("register"))
        if password != confirm_password:
            flash("Passwords do not match.", "danger")
            return redirect(url_for("register"))
        hashed_password = generate_password_hash(password)

        # Check if email already exists (case-insensitive)
        existing_user = User.query.filter(User.email.ilike(email)).first()

        if existing_user:
            flash("Email already registered.", "danger")
            return redirect(url_for("register"))

        new_user = User(
            username=username,
            email=email,
            password=hashed_password,
            is_admin=False,
        )

        db.session.add(new_user)
        db.session.commit()

        flash("Registration successful! Please login.", "success")
        return redirect(url_for("login"))

    return render_template("register.html")


@app.route("/logout", methods=["POST"])
def logout():
    session.clear()
    session.modified = True
    flash("You have been logged out.", "info")
    return redirect(url_for("home"))


@app.route("/wishlist")
def wishlist_page():
    current_user = get_current_user()
    if not current_user:
        return redirect(url_for("login"))

    wishlist_items = (
        Wishlist.query.join(Product, Wishlist.product_id == Product.id)
        .filter(Wishlist.user_id == current_user.id, Product.is_active == True)
        .order_by(Wishlist.created_at.desc())
        .all()
    )

    return render_template("wishlist.html", wishlist_items=wishlist_items)


@app.route("/wishlist/add/<int:product_id>", methods=["POST"])
def add_to_wishlist(product_id):
    current_user = get_current_user()
    if not current_user:
        return redirect(url_for("login"))

    product = Product.query.get_or_404(product_id)
    if not product.is_active:
        flash("This product is currently unavailable.", "warning")
        return redirect(request.referrer or url_for("products"))

    existing = Wishlist.query.filter_by(user_id=current_user.id, product_id=product_id).first()
    if not existing:
        db.session.add(Wishlist(user_id=current_user.id, product_id=product_id))
        db.session.commit()

    return redirect(request.referrer or url_for("products"))


@app.route("/wishlist/remove/<int:product_id>", methods=["POST"])
def remove_from_wishlist(product_id):
    current_user = get_current_user()
    if not current_user:
        return redirect(url_for("login"))

    existing = Wishlist.query.filter_by(user_id=current_user.id, product_id=product_id).first()
    if existing:
        db.session.delete(existing)
        db.session.commit()

    return redirect(request.referrer or url_for("wishlist_page"))


MAX_PRODUCT_NAME_LENGTH = 500
MAX_PRODUCT_CATEGORY_LENGTH = 100
MAX_SOURCE_PLATFORM_LENGTH = 100
MAX_PRODUCT_IMAGE_LENGTH = 500


def validate_product_field_lengths(name, category, source_platform, image):
    """Validates bounded product text fields against database column limits."""
    if len(name) > MAX_PRODUCT_NAME_LENGTH:
        return f"Product name cannot exceed {MAX_PRODUCT_NAME_LENGTH} characters."
    if len(category) > MAX_PRODUCT_CATEGORY_LENGTH:
        return f"Category cannot exceed {MAX_PRODUCT_CATEGORY_LENGTH} characters."
    if len(source_platform) > MAX_SOURCE_PLATFORM_LENGTH:
        return f"Source platform cannot exceed {MAX_SOURCE_PLATFORM_LENGTH} characters."
    if len(image) > MAX_PRODUCT_IMAGE_LENGTH:
        return f"Product image path/URL cannot exceed {MAX_PRODUCT_IMAGE_LENGTH} characters."
    return None


@app.route("/admin", methods=["GET", "POST"])
@admin_required
def admin():
    form_data = None

    if request.method == "POST":
        name = request.form.get("name", "").strip()
        category = request.form.get("category", "").strip()
        image = request.form.get("image", "").strip()
        description = request.form.get("description", "").strip()
        price_raw = request.form.get("price", "").strip()
        stock_raw = request.form.get("stock", "").strip()
        source_platform = request.form.get("source_platform", "Meesho").strip() or "Meesho"
        source_product_url = request.form.get("source_product_url", "").strip()
        source_price_raw = request.form.get("source_price", "").strip()
        is_active = request.form.get("is_active", "1") in ("1", "true", "True", "on", True, 1)

        product_image_file = request.files.get("product_image_file")
        if product_image_file and product_image_file.filename:
            if not is_valid_image_upload(product_image_file):
                flash("Invalid product image file. Please upload a valid PNG, JPG, JPEG, or WebP image.", "danger")
                image = ""
            else:
                image = upload_image_asset(product_image_file, "product")

        length_error = validate_product_field_lengths(name, category, source_platform, image)
        if not name or not category or not image or not description:
            flash("Please fill in all required product fields.", "danger")
            form_data = request.form
        elif length_error:
            flash(length_error, "danger")
            form_data = request.form
        else:
            try:
                price = float(price_raw)
                stock = int(stock_raw)
                if price <= 0:
                    flash("Price must be greater than 0.", "danger")
                    form_data = request.form
                elif stock < 0:
                    flash("Stock quantity cannot be negative.", "danger")
                    form_data = request.form
                else:
                    source_price = None
                    if source_price_raw != "":
                        try:
                            source_price = float(source_price_raw)
                            if source_price < 0:
                                flash("Source price cannot be negative.", "danger")
                                source_price = None
                        except ValueError:
                            flash("Please enter a valid numeric source price.", "danger")

                    if source_product_url and not (source_product_url.startswith("http://") or source_product_url.startswith("https://")):
                        flash("Source product URL must start with http:// or https://", "warning")

                    new_product = Product(
                        name=name,
                        price=price,
                        image=image,
                        category=category,
                        description=description,
                        stock=stock,
                        source_platform=source_platform,
                        source_product_url=source_product_url or None,
                        source_price=source_price,
                        is_active=is_active,
                    )
                    try:
                        db.session.add(new_product)
                        db.session.commit()
                        flash(f"Product '{new_product.name}' added successfully!", "success")
                    except SQLAlchemyError as e:
                        db.session.rollback()
                        print(f"Admin dashboard add product error: {e}")
                        flash("Could not save product due to a database error. Please check your inputs and try again.", "danger")
                        form_data = request.form
            except ValueError:
                flash("Invalid price or stock value entered.", "danger")
                form_data = request.form

    # Fetch all products
    products = Product.query.order_by(Product.id.desc()).all()

    # Dashboard statistics
    total_products = Product.query.count()
    total_users = User.query.count()
    total_orders = Order.query.count()
    pending_verification_count = Order.query.filter_by(payment_status="Verification Required").count()

    total_revenue = db.session.query(
        func.sum(Order.total_amount)
    ).filter(
        Order.status != "Cancelled",
        or_(Order.payment_status.is_(None), Order.payment_status != "Failed"),
    ).scalar() or 0

    return render_template(
        "admin.html",
        products=products,
        total_products=total_products,
        total_users=total_users,
        total_orders=total_orders,
        total_revenue=total_revenue,
        pending_verification_count=pending_verification_count,
        form_data=form_data,
    )


@app.route("/admin/products")
@admin_required
def admin_products():
    search_query = request.args.get("q", "").strip()
    selected_category = request.args.get("category", "").strip()
    status_filter = request.args.get("status", "").strip().lower()

    query = Product.query
    if search_query:
        search_term = f"%{search_query}%"
        query = query.filter(
            or_(
                Product.name.ilike(search_term),
                Product.category.ilike(search_term),
                Product.description.ilike(search_term),
                Product.source_platform.ilike(search_term),
            )
        )
    if selected_category:
        query = query.filter(Product.category.ilike(selected_category))

    if status_filter == "active":
        query = query.filter(Product.is_active == True)
    elif status_filter == "inactive":
        query = query.filter(Product.is_active == False)

    products = query.order_by(Product.id.desc()).all()

    all_products = Product.query.all()
    total_products = len(all_products)
    active_count = sum(1 for p in all_products if p.is_active)
    inactive_count = total_products - active_count
    in_stock_count = sum(1 for p in all_products if p.stock > 3)
    low_stock_count = sum(1 for p in all_products if 0 < p.stock <= 3)
    out_of_stock_count = sum(1 for p in all_products if p.stock <= 0)
    categories = sorted({p.category for p in all_products if p.category})

    return render_template(
        "admin_products.html",
        products=products,
        total_products=total_products,
        active_count=active_count,
        inactive_count=inactive_count,
        in_stock_count=in_stock_count,
        low_stock_count=low_stock_count,
        out_of_stock_count=out_of_stock_count,
        categories=categories,
        search_query=search_query,
        selected_category=selected_category,
        status_filter=status_filter,
    )


@app.route("/admin/product/add", methods=["GET", "POST"])
@app.route("/admin/products/add", methods=["GET", "POST"])
@admin_required
def admin_add_product():
    all_products = Product.query.all()
    categories = sorted({p.category for p in all_products if p.category})

    if request.method == "POST":
        name = request.form.get("name", "").strip()
        category = request.form.get("category", "").strip()
        image = request.form.get("image", "").strip()
        description = request.form.get("description", "").strip()
        price_raw = request.form.get("price", "").strip()
        stock_raw = request.form.get("stock", "").strip()
        source_platform = request.form.get("source_platform", "Meesho").strip() or "Meesho"
        source_product_url = request.form.get("source_product_url", "").strip()
        source_price_raw = request.form.get("source_price", "").strip()
        is_active = request.form.get("is_active") in ("1", "true", "True", "on", True, 1)

        product_image_file = request.files.get("product_image_file")
        if product_image_file and product_image_file.filename:
            if not is_valid_image_upload(product_image_file):
                flash("Invalid product image file. Please upload a valid PNG, JPG, JPEG, or WebP image.", "danger")
                return render_template("admin_add_product.html", categories=categories, form_data=request.form)
            image = upload_image_asset(product_image_file, "product")

        if not name or not category or not image or not description:
            flash("Please fill in all required product fields.", "danger")
            return render_template("admin_add_product.html", categories=categories, form_data=request.form)

        length_error = validate_product_field_lengths(name, category, source_platform, image)
        if length_error:
            flash(length_error, "danger")
            return render_template("admin_add_product.html", categories=categories, form_data=request.form)

        try:
            price = float(price_raw)
            if price <= 0:
                flash("Price must be greater than 0.", "danger")
                return render_template("admin_add_product.html", categories=categories, form_data=request.form)
        except ValueError:
            flash("Please enter a valid numeric selling price.", "danger")
            return render_template("admin_add_product.html", categories=categories, form_data=request.form)

        try:
            stock = int(stock_raw)
            if stock < 0:
                flash("Stock quantity cannot be negative.", "danger")
                return render_template("admin_add_product.html", categories=categories, form_data=request.form)
        except ValueError:
            flash("Please enter a valid numeric stock quantity.", "danger")
            return render_template("admin_add_product.html", categories=categories, form_data=request.form)

        source_price = None
        if source_price_raw != "":
            try:
                source_price = float(source_price_raw)
                if source_price < 0:
                    flash("Source price cannot be negative.", "danger")
                    return render_template("admin_add_product.html", categories=categories, form_data=request.form)
            except ValueError:
                flash("Please enter a valid numeric source price.", "danger")
                return render_template("admin_add_product.html", categories=categories, form_data=request.form)

        if source_product_url and not (source_product_url.startswith("http://") or source_product_url.startswith("https://")):
            flash("Source product URL must start with http:// or https://", "danger")
            return render_template("admin_add_product.html", categories=categories, form_data=request.form)

        new_product = Product(
            name=name,
            price=price,
            image=image,
            category=category,
            description=description,
            stock=stock,
            source_platform=source_platform,
            source_product_url=source_product_url or None,
            source_price=source_price,
            is_active=is_active,
        )

        try:
            db.session.add(new_product)
            db.session.commit()
        except SQLAlchemyError as e:
            db.session.rollback()
            print(f"Admin add product error: {e}")
            flash("Could not save product due to a database error. Please check your inputs and try again.", "danger")
            return render_template("admin_add_product.html", categories=categories, form_data=request.form)

        flash(f"Product '{new_product.name}' added successfully!", "success")
        return redirect(url_for("admin_products"))

    return render_template("admin_add_product.html", categories=categories, form_data={"source_platform": "Meesho", "is_active": "1"})


@app.route("/admin/orders")
@admin_required
def admin_orders():
    search_query = request.args.get("q", "").strip()
    status_filter = request.args.get("status", "").strip()
    payment_status_filter = request.args.get("payment_status", "").strip()
    fulfillment_status_filter = request.args.get("fulfillment_status", "").strip()

    query = Order.query

    if search_query:
        search_term = f"%{search_query}%"
        query = query.filter(
            or_(
                Order.order_number.ilike(search_term),
                Order.shipping_full_name.ilike(search_term),
                Order.shipping_phone.ilike(search_term),
                Order.payment_reference.ilike(search_term),
                Order.fulfillments.any(OrderFulfillment.supplier_order_id.ilike(search_term)),
            )
        )

    if status_filter:
        query = query.filter(Order.status == status_filter)

    if payment_status_filter:
        query = query.filter(Order.payment_status == payment_status_filter)

    orders = query.order_by(Order.created_at.desc()).all()
    all_orders = Order.query.all()

    total_orders_count = len(all_orders)
    shipped_count = sum(1 for o in all_orders if o.status == "Shipped")
    delivered_count = sum(1 for o in all_orders if o.status == "Delivered")
    verification_required_count = sum(1 for o in all_orders if o.payment_status == "Verification Required")
    paid_count = sum(1 for o in all_orders if o.payment_status == "Paid")
    ready_to_fulfill_count = sum(1 for o in all_orders if o.is_ready_to_fulfill)

    if fulfillment_status_filter:
        if fulfillment_status_filter.lower() == "ready_to_fulfill":
            orders = [o for o in orders if o.is_ready_to_fulfill]
        else:
            orders = [
                o for o in orders
                if o.effective_fulfillment_status.lower() == fulfillment_status_filter.lower()
            ]

    return render_template(
        "admin_orders.html",
        orders=orders,
        total_orders_count=total_orders_count,
        shipped_count=shipped_count,
        delivered_count=delivered_count,
        search_query=search_query,
        status_filter=status_filter,
        payment_status_filter=payment_status_filter,
        fulfillment_status_filter=fulfillment_status_filter,
        verification_required_count=verification_required_count,
        paid_count=paid_count,
        ready_to_fulfill_count=ready_to_fulfill_count,
    )


@app.route("/admin/payment-settings", methods=["GET", "POST"])
@admin_required
def admin_payment_settings():
    settings = PaymentSetting.get_settings()

    if request.method == "POST":
        upi_id = request.form.get("upi_id", "").strip()
        upi_instructions = request.form.get("upi_instructions", "").strip()
        is_upi_enabled = "is_upi_enabled" in request.form
        is_cod_enabled = "is_cod_enabled" in request.form

        if is_upi_enabled and not upi_id:
            flash("UPI ID cannot be empty when UPI payment is enabled.", "danger")
            return render_template("admin_payment_settings.html", settings=settings)

        qr_file = request.files.get("upi_qr_image")
        if qr_file and qr_file.filename:
            if not is_valid_image_upload(qr_file):
                flash("Invalid image format for QR code. Please upload a valid PNG, JPG, JPEG, or WebP image.", "danger")
                return render_template("admin_payment_settings.html", settings=settings)
            settings.upi_qr_image = upload_image_asset(qr_file, "qr")

        settings.upi_id = upi_id
        settings.upi_instructions = upi_instructions
        settings.is_upi_enabled = is_upi_enabled
        settings.is_cod_enabled = is_cod_enabled

        whatsapp_number_raw = request.form.get("whatsapp_number", "").strip()
        whatsapp_number = ""
        if whatsapp_number_raw:
            digits = re.sub(r"\D", "", whatsapp_number_raw)
            if len(digits) == 10:
                whatsapp_number = f"+91 {digits}"
            elif len(digits) == 12 and digits.startswith("91"):
                whatsapp_number = f"+91 {digits[2:]}"
            elif len(digits) == 11 and digits.startswith("0"):
                whatsapp_number = f"+91 {digits[1:]}"
            elif 10 <= len(digits) <= 15:
                whatsapp_number = f"+{digits}"
            else:
                flash("Invalid WhatsApp number format. Please enter a valid 10-digit mobile number (e.g. +91 9876543210).", "danger")
                return render_template("admin_payment_settings.html", settings=settings)

        settings.whatsapp_number = whatsapp_number

        db.session.commit()
        flash("UPI Payment settings updated successfully!", "success")
        return redirect(url_for("admin_payment_settings"))

    return render_template("admin_payment_settings.html", settings=settings)


@app.route("/admin/order/<int:order_id>", methods=["GET", "POST"])
@app.route("/admin/orders/<int:order_id>", methods=["GET", "POST"])
@admin_required
def admin_order_details(order_id):
    order = Order.query.get_or_404(order_id)

    allowed_statuses = [
        "Pending",
        "Confirmed",
        "Processing",
        "Packed",
        "Shipped",
        "Delivered",
        "Cancelled",
    ]

    allowed_fulfillment_statuses = [
        "Not Ordered",
        "Ordered on Meesho",
        "Shipped",
        "Out for Delivery",
        "Delivered",
        "Cancelled",
        "Return Requested",
        "Returned",
    ]

    if request.method == "POST":
        new_status = request.form.get("status", "").strip()
        if new_status in allowed_statuses:
            previous_status = order.status
            if previous_status != "Cancelled" and new_status == "Cancelled":
                cancel_order_safely(order)
            elif previous_status == "Cancelled" and new_status != "Cancelled":
                for item in order.items:
                    if item.product_id:
                        prod = db.session.get(Product, item.product_id)
                        if prod:
                            qty = item.quantity or 0
                            if prod.stock < qty:
                                flash(f"Cannot uncancel order: insufficient stock for '{prod.name}' (available: {prod.stock}, needed: {qty}).", "danger")
                                return redirect(url_for("admin_order_details", order_id=order.id))
                for item in order.items:
                    if item.product_id:
                        prod = db.session.get(Product, item.product_id)
                        if prod:
                            prod.stock = max(0, prod.stock - (item.quantity or 0))
                order.status = new_status
            else:
                order.status = new_status

            db.session.commit()
            flash(f"Order #{order.order_number} status updated to '{new_status}'!", "success")
            return redirect(url_for("admin_order_details", order_id=order.id))
        else:
            flash("Invalid status selected.", "danger")

    return render_template(
        "admin_order_details.html",
        order=order,
        status_options=allowed_statuses,
        fulfillment_status_options=allowed_fulfillment_statuses,
    )


@app.route("/admin/order/<int:order_id>/fulfillment/init", methods=["POST"])
@admin_required
def admin_init_order_fulfillments(order_id):
    """Controlled POST action to initialize missing OrderFulfillment records for legacy orders."""
    order = Order.query.get_or_404(order_id)
    before_count = OrderFulfillment.query.filter_by(order_id=order.id).count()
    ensure_order_fulfillments(order)
    after_count = OrderFulfillment.query.filter_by(order_id=order.id).count()
    created_count = max(0, after_count - before_count)
    if created_count > 0:
        flash(f"Initialized {created_count} fulfillment record(s) for Order #{order.order_number}.", "success")
    else:
        flash(f"All fulfillment records for Order #{order.order_number} are already initialized.", "info")
    return redirect(url_for("admin_order_details", order_id=order.id))


@app.route("/admin/order/<int:order_id>/fulfillment", methods=["POST"])
@admin_required
def admin_update_fulfillment(order_id):
    order = Order.query.get_or_404(order_id)
    fulfillment_id = request.form.get("fulfillment_id", type=int)
    order_item_id = request.form.get("order_item_id", type=int)

    fulfillment = None
    if fulfillment_id:
        fulfillment = OrderFulfillment.query.filter_by(id=fulfillment_id, order_id=order.id).first()
    elif order_item_id:
        order_item = OrderItem.query.filter_by(id=order_item_id, order_id=order.id).first()
        if order_item:
            fulfillment = OrderFulfillment.query.filter_by(order_item_id=order_item.id, order_id=order.id).first()
            if not fulfillment:
                source_url = None
                source_cost = None
                supplier_name = "Meesho"
                if order_item.product_id:
                    prod = db.session.get(Product, order_item.product_id)
                    if prod:
                        source_url = prod.source_product_url
                        source_cost = prod.source_price
                        supplier_name = prod.source_platform or "Meesho"
                fulfillment = OrderFulfillment(
                    order_id=order.id,
                    order_item_id=order_item.id,
                    product_name=order_item.product_name,
                    supplier=supplier_name,
                    supplier_product_url=source_url,
                    supplier_unit_cost=source_cost,
                    fulfillment_status="Not Ordered",
                )
                db.session.add(fulfillment)
                db.session.flush()

    if not fulfillment:
        flash("Fulfillment record not found for this order.", "danger")
        return redirect(url_for("admin_order_details", order_id=order.id))

    supplier = request.form.get("supplier", "Meesho").strip() or "Meesho"
    supplier_order_id = request.form.get("supplier_order_id", "").strip() or None
    supplier_unit_cost_raw = request.form.get("supplier_unit_cost", "").strip()
    courier_name = request.form.get("courier_name", "").strip() or None
    tracking_number = request.form.get("tracking_number", "").strip() or None
    tracking_url = request.form.get("tracking_url", "").strip() or None
    fulfillment_status = request.form.get("fulfillment_status", "Not Ordered").strip()
    fulfillment_notes = request.form.get("fulfillment_notes", "").strip() or None

    # Quick action override if "Mark as Ordered" button inside form was pressed
    if request.form.get("quick_mark_ordered"):
        fulfillment_status = "Ordered on Meesho"

    allowed_fulfillment_statuses = [
        "Not Ordered",
        "Ordered on Meesho",
        "Shipped",
        "Out for Delivery",
        "Delivered",
        "Cancelled",
        "Return Requested",
        "Returned",
    ]

    if fulfillment_status not in allowed_fulfillment_statuses:
        flash("Invalid fulfillment status selected.", "danger")
        return redirect(url_for("admin_order_details", order_id=order.id))

    supplier_unit_cost = None
    if supplier_unit_cost_raw:
        try:
            supplier_unit_cost = float(supplier_unit_cost_raw)
            if supplier_unit_cost < 0:
                flash("Supplier cost cannot be negative.", "danger")
                return redirect(url_for("admin_order_details", order_id=order.id))
        except ValueError:
            flash("Invalid supplier cost format. Please enter a valid number.", "danger")
            return redirect(url_for("admin_order_details", order_id=order.id))

    supplier_product_url = request.form.get("supplier_product_url")
    if supplier_product_url is not None:
        clean_url = supplier_product_url.strip()
        if clean_url:
            if not (clean_url.startswith("http://") or clean_url.startswith("https://")):
                clean_url = "https://" + clean_url
            fulfillment.supplier_product_url = clean_url
        else:
            fulfillment.supplier_product_url = None

    if tracking_url and not is_valid_http_url(tracking_url):
        flash("Invalid tracking URL. Only valid HTTP or HTTPS URLs (e.g. https://...) are allowed.", "danger")
        return redirect(url_for("admin_order_details", order_id=order.id))

    fulfillment.supplier = supplier
    fulfillment.supplier_order_id = supplier_order_id
    fulfillment.supplier_unit_cost = supplier_unit_cost
    fulfillment.courier_name = courier_name
    fulfillment.tracking_number = tracking_number
    fulfillment.tracking_url = tracking_url
    fulfillment.fulfillment_status = fulfillment_status
    fulfillment.fulfillment_notes = fulfillment_notes

    # Update lifecycle timestamps
    now = datetime.utcnow()
    if fulfillment_status == "Ordered on Meesho" and not fulfillment.ordered_at:
        fulfillment.ordered_at = now
    elif fulfillment_status == "Shipped":
        if not fulfillment.ordered_at:
            fulfillment.ordered_at = now
        if not fulfillment.shipped_at:
            fulfillment.shipped_at = now
    elif fulfillment_status == "Delivered":
        if not fulfillment.ordered_at:
            fulfillment.ordered_at = now
        if not fulfillment.shipped_at:
            fulfillment.shipped_at = now
        if not fulfillment.delivered_at:
            fulfillment.delivered_at = now

    # Synchronize parent order status accurately without premature Delivered on partial fulfillment
    all_non_cancelled = [
        f.fulfillment_status for f in order.fulfillments if f.fulfillment_status != "Cancelled"
    ]
    eff_status = order.effective_fulfillment_status
    if all_non_cancelled and all(s == "Delivered" for s in all_non_cancelled):
        if order.status != "Delivered":
            order.status = "Delivered"
    elif eff_status in ("Shipped", "Out for Delivery", "Partially Shipped", "Partially Delivered") and order.status in ["Pending", "Confirmed", "Processing", "Packed"]:
        order.status = "Shipped"
    elif fulfillment_status == "Ordered on Meesho" and order.status in ["Pending", "Confirmed"]:
        order.status = "Processing"

    db.session.commit()
    flash(f"Fulfillment details saved for '{fulfillment.product_name or 'Item'}'. Status: '{fulfillment_status}'.", "success")
    return redirect(url_for("admin_order_details", order_id=order.id))


@app.route("/admin/order/<int:order_id>/fulfillment/<int:fulfillment_id>/mark-ordered", methods=["POST"])
@admin_required
def admin_mark_fulfillment_ordered(order_id, fulfillment_id):
    """One-click quick action to mark a fulfillment item as 'Ordered on Meesho'."""
    order = Order.query.get_or_404(order_id)
    fulfillment = OrderFulfillment.query.filter_by(id=fulfillment_id, order_id=order.id).first_or_404()

    fulfillment.fulfillment_status = "Ordered on Meesho"
    if not fulfillment.ordered_at:
        fulfillment.ordered_at = datetime.utcnow()

    # Synchronize parent order status if appropriate
    if order.status in ["Pending", "Confirmed"]:
        order.status = "Processing"

    db.session.commit()
    flash(f"Item '{fulfillment.product_name or 'Product'}' marked as 'Ordered on Meesho'!", "success")
    return redirect(url_for("admin_order_details", order_id=order.id))


@app.route("/admin/order/<int:order_id>/payment-screenshot")
@admin_required
def admin_payment_screenshot(order_id):
    """Serves private payment verification screenshots exclusively to authenticated admins."""
    order = Order.query.get_or_404(order_id)
    ref = order.payment_screenshot
    if not ref:
        abort(404)

    if ref.startswith("cld_private:"):
        if not is_cloudinary_configured():
            abort(503)
        _configure_cloudinary()
        import cloudinary.utils
        raw_id = ref[len("cld_private:"):]
        if "." in raw_id:
            public_id, ext = raw_id.rsplit(".", 1)
        else:
            public_id, ext = raw_id, "jpg"
        signed_url = cloudinary.utils.private_download_url(
            public_id,
            ext,
            resource_type="image",
            expires_at=int(time.time()) + 300,
        )
        resp = make_response(redirect(signed_url))
        resp.headers["Cache-Control"] = "no-store, private"
        return resp

    if ref.startswith("http://") or ref.startswith("https://"):
        resp = make_response(redirect(ref))
        resp.headers["Cache-Control"] = "no-store, private"
        return resp

    safe_name = secure_filename(os.path.basename(ref))
    if not safe_name:
        abort(404)
    for folder in (PAYMENT_UPLOAD_FOLDER, LEGACY_PAYMENT_UPLOAD_FOLDER):
        candidate = os.path.join(folder, safe_name)
        if os.path.isfile(candidate):
            resp = make_response(send_from_directory(folder, safe_name))
            resp.headers["Cache-Control"] = "no-store, private"
            return resp
    abort(404)


@app.route("/admin/order/<int:order_id>/verify-payment", methods=["POST"])
@admin_required
def admin_verify_payment(order_id):
    order = Order.query.get_or_404(order_id)
    action = request.form.get("action", "").strip().lower()
    admin_notes = request.form.get("admin_notes", "").strip()

    if action == "confirm":
        order.payment_status = "Paid"
        order.payment_verified_at = datetime.utcnow()
        if admin_notes:
            order.payment_notes = admin_notes
        db.session.commit()
        flash(f"Payment for Order #{order.order_number} has been verified and confirmed as 'Paid'!", "success")
    elif action == "reject":
        try:
            was_cancelled = cancel_order_safely(order)
            order.payment_status = "Failed"
            if admin_notes:
                order.payment_notes = admin_notes
            db.session.commit()
            if was_cancelled:
                flash(
                    f"Payment for Order #{order.order_number} has been marked as 'Failed' (Rejected). Order cancelled and stock restored.",
                    "warning",
                )
            else:
                flash(f"Payment for Order #{order.order_number} has been marked as 'Failed' (Rejected).", "warning")
        except Exception:
            db.session.rollback()
            flash("Could not reject payment due to an internal error. Please try again.", "danger")
    else:
        flash("Invalid payment verification action.", "danger")

    return redirect(url_for("admin_order_details", order_id=order.id))


@app.route("/admin/order/<int:order_id>/status", methods=["POST"])
@admin_required
def change_order_status(order_id):
    order = Order.query.get_or_404(order_id)

    if order.status == "Cancelled":
        flash(f"Cannot advance status for cancelled Order #{order.order_number}.", "warning")
        return redirect(request.referrer or url_for("admin_orders"))

    if order.payment_status == "Failed":
        flash(f"Cannot advance Order #{order.order_number} because payment verification failed.", "danger")
        return redirect(request.referrer or url_for("admin_orders"))

    status_flow = [
        "Pending",
        "Confirmed",
        "Processing",
        "Packed",
        "Shipped",
        "Delivered"
    ]

    if order.status in status_flow:
        current = status_flow.index(order.status)
        if current < len(status_flow) - 1:
            order.status = status_flow[current + 1]
            db.session.commit()
            flash(f"Order #{order.order_number} advanced to '{order.status}'!", "success")

    return redirect(request.referrer or url_for("admin_orders"))



@app.route("/admin/users")
@admin_required
def admin_users():
    search_query = request.args.get("q", "").strip()
    role_filter = request.args.get("role", "").strip().lower()

    query = User.query

    if search_query:
        search_term = f"%{search_query}%"
        query = query.filter(
            or_(
                User.username.ilike(search_term),
                User.email.ilike(search_term),
            )
        )

    if role_filter == "admin":
        query = query.filter(User.is_admin.is_(True))
    elif role_filter == "customer":
        query = query.filter(User.is_admin.is_(False))

    users = query.order_by(User.id.desc()).all()

    all_users = User.query.all()
    total_users = len(all_users)
    total_admins = sum(1 for u in all_users if u.is_admin)
    total_customers = total_users - total_admins

    # Map user order counts and total spent
    user_order_stats = {}
    for u in users:
        user_orders = u.orders or []
        user_order_stats[u.id] = {
            "order_count": len(user_orders),
            "total_spent": calculate_orders_total_spent(user_orders),
        }

    return render_template(
        "admin_users.html",
        users=users,
        total_users=total_users,
        total_admins=total_admins,
        total_customers=total_customers,
        search_query=search_query,
        role_filter=role_filter,
        user_order_stats=user_order_stats,
    )


@app.route("/admin/user/<int:user_id>")
@app.route("/admin/users/<int:user_id>")
@admin_required
def admin_user_details(user_id):
    target_user = User.query.get_or_404(user_id)
    orders = (
        Order.query.filter_by(user_id=target_user.id)
        .order_by(Order.created_at.desc())
        .all()
    )

    total_orders = len(orders)
    total_spent = calculate_orders_total_spent(orders)
    wishlist_count = Wishlist.query.filter_by(user_id=target_user.id).count()

    return render_template(
        "admin_user_details.html",
        user=target_user,
        orders=orders,
        total_orders=total_orders,
        total_spent=total_spent,
        wishlist_count=wishlist_count,
    )


@app.route("/admin/user/<int:user_id>/toggle-admin", methods=["POST"])
@app.route("/admin/users/<int:user_id>/toggle-admin", methods=["POST"])
@admin_required
def admin_toggle_user_status(user_id):
    target_user = User.query.get_or_404(user_id)
    current_admin = get_current_user()

    # Safety checks to prevent admin lockout:
    # 1. Prevent logged-in admin from demoting themselves
    if current_admin and current_admin.id == target_user.id and target_user.is_admin:
        flash("Action Blocked: You cannot revoke your own administrator privileges to prevent accidental lockout.", "danger")
        return redirect(request.referrer or url_for("admin_user_details", user_id=target_user.id))

    # 2. Prevent demoting configured system/default admin accounts
    if target_user.email and target_user.email.lower() in get_protected_admin_emails() and target_user.is_admin:
        flash(f"Action Blocked: Designated system administrator ({target_user.email}) privileges cannot be revoked.", "warning")
        return redirect(request.referrer or url_for("admin_user_details", user_id=target_user.id))

    # 3. Prevent demoting the last remaining active administrator
    if target_user.is_admin:
        active_admin_count = User.query.filter_by(is_admin=True).count()
        if active_admin_count <= 1:
            flash("Action Blocked: Cannot revoke privileges for the only remaining active administrator in the store.", "danger")
            return redirect(request.referrer or url_for("admin_user_details", user_id=target_user.id))

    # Toggle the admin status safely
    target_user.is_admin = not target_user.is_admin
    db.session.commit()

    new_role = "Administrator" if target_user.is_admin else "Customer"
    flash(f"User '{target_user.username}' ({target_user.email}) status successfully updated to {new_role}!", "success")

    return redirect(request.referrer or url_for("admin_user_details", user_id=target_user.id))



def restore_order_item_stock(order):
    """Restores product inventory for every catalog item attached to an order."""
    for item in order.items:
        if item.product_id:
            prod = db.session.get(Product, item.product_id)
            if prod:
                prod.stock = (prod.stock or 0) + (item.quantity or 0)


def cancel_order_safely(order):
    """
    Transitions an active order to Cancelled once, restoring item stock once and
    cancelling non-terminal OrderFulfillment records without double-restoring.
    """
    if order.status == "Cancelled":
        return False

    restore_order_item_stock(order)
    order.status = "Cancelled"
    for fulfillment in order.fulfillments:
        if fulfillment.fulfillment_status not in ("Cancelled", "Returned"):
            fulfillment.fulfillment_status = "Cancelled"
    return True


def is_order_counted_in_spend(order):
    """Excludes cancelled orders and failed payments from spend/revenue totals."""
    return order.status != "Cancelled" and order.payment_status != "Failed"


def calculate_orders_total_spent(orders):
    """Calculates total spending across valid (non-cancelled, non-failed) orders."""
    return sum(
        (order.total_amount or 0.0)
        for order in orders
        if is_order_counted_in_spend(order)
    )


def reserve_product_stock(product_id, quantity):
    """
    Atomically reserves `quantity` units of an active product using a conditional
    SQL UPDATE (`stock >= quantity`) that is concurrency-safe on both PostgreSQL
    and SQLite. Returns True if reserved, False otherwise.
    """
    if quantity <= 0:
        return False

    result = db.session.execute(
        db.update(Product)
        .where(
            Product.id == product_id,
            Product.is_active.is_(True),
            Product.stock >= quantity,
        )
        .values(stock=Product.stock - quantity),
        execution_options={"synchronize_session": False},
    )
    return (result.rowcount or 0) == 1


def _normalize_cart_dict(raw_cart):
    """Normalizes a session cart dict into {str(product_id): positive_int_qty}."""
    cleaned = {}
    if not isinstance(raw_cart, dict):
        return cleaned
    for pid_str, qty_val in raw_cart.items():
        if not str(pid_str).isdigit():
            continue
        try:
            qty = int(qty_val)
        except (TypeError, ValueError):
            continue
        if qty > 0:
            cleaned[str(int(pid_str))] = qty
    return cleaned


def _get_db_cart_dict(user_id):
    """Loads persisted CartItem rows for user_id as {str(product_id): quantity}."""
    rows = (
        CartItem.query.filter_by(user_id=user_id)
        .order_by(CartItem.id.asc())
        .all()
    )
    return {str(row.product_id): int(row.quantity) for row in rows if row.quantity and row.quantity > 0}


def _sync_session_cart(cart_dict, user_id=None):
    """Synchronizes Flask session cart state with persisted or guest cart contents."""
    normalized = _normalize_cart_dict(cart_dict)
    session["cart"] = normalized
    if user_id is not None:
        session["cart_user_id"] = user_id
        session["_synced_db_cart"] = dict(normalized)
    else:
        session.pop("cart_user_id", None)
        session.pop("_synced_db_cart", None)
    session.modified = True
    return normalized


def _upsert_cart_items(user_id, raw_cart):
    """Safely adds active, in-stock cart items into user_id's persisted CartItem rows."""
    normalized = _normalize_cart_dict(raw_cart)
    if not normalized:
        return

    changed = False
    for pid_str, qty in normalized.items():
        pid = int(pid_str)
        product = db.session.get(Product, pid)
        if not product or not product.is_active or (product.stock or 0) <= 0:
            continue
        existing = CartItem.query.filter_by(user_id=user_id, product_id=pid).first()
        if existing:
            new_qty = min((existing.quantity or 0) + qty, product.stock)
            if new_qty != existing.quantity:
                existing.quantity = new_qty
                changed = True
        else:
            db.session.add(CartItem(user_id=user_id, product_id=pid, quantity=min(qty, product.stock)))
            changed = True

    if changed:
        db.session.commit()


def _ensure_user_db_cart_synced(user_id):
    """Adopts unsynced session cart items into DB for user_id when not owned by another user."""
    session_cart = _normalize_cart_dict(session.get("cart", {}))
    cart_user_id = session.get("cart_user_id")
    synced_snapshot = session.get("_synced_db_cart")

    if cart_user_id is None and session_cart and synced_snapshot is None:
        _upsert_cart_items(user_id, session_cart)


def _merge_guest_cart_into_user_cart(user_id, guest_cart, prev_cart_user_id=None):
    """Merges an anonymous guest cart into user_id's persistent CartItem rows on login."""
    if prev_cart_user_id is not None:
        return
    _upsert_cart_items(user_id, guest_cart)


def get_effective_cart(current_user=None):
    """
    Returns the active cart dictionary {str(product_id): quantity}.
    Authenticated users read persisted CartItem rows; guest users use session['cart'].
    Direct session['cart'] overrides in isolated test setups remain supported.
    """
    if current_user is None:
        current_user = get_current_user()

    session_cart = _normalize_cart_dict(session.get("cart", {}))
    if not current_user:
        return session_cart

    cart_user_id = session.get("cart_user_id")
    synced_snapshot = session.get("_synced_db_cart")

    if synced_snapshot is None and session_cart and cart_user_id is None:
        return session_cart
    if synced_snapshot is not None and cart_user_id == current_user.id and session_cart != _normalize_cart_dict(synced_snapshot):
        return session_cart

    db_cart = _get_db_cart_dict(current_user.id)
    if db_cart != session_cart or cart_user_id != current_user.id:
        _sync_session_cart(db_cart, user_id=current_user.id)
    return db_cart


def calculate_order_totals(subtotal):
    """Single source of truth for shipping (permanently 0), discount, and grand total calculations."""
    shipping = 0
    discount = round(subtotal * 0.10, 2) if subtotal >= 30000 else 0
    grand_total = round(subtotal + shipping - discount, 2)
    return shipping, discount, grand_total


def get_cart_summary():
    cart = get_effective_cart()
    product_ids = [int(pid) for pid in cart.keys() if str(pid).isdigit()]

    products = Product.query.filter(Product.id.in_(product_ids)).all() if product_ids else []
    product_lookup = {product.id: product for product in products}

    cart_products = []
    subtotal = 0.0

    for product_id in product_ids:
        product = product_lookup.get(product_id)
        if not product:
            continue

        quantity = int(cart.get(str(product_id), 0))
        if quantity <= 0:
            continue

        item_subtotal = product.price * quantity
        subtotal += item_subtotal
        cart_products.append({
            "product": product,
            "quantity": quantity,
            "item_subtotal": item_subtotal,
        })

    shipping, discount, grand_total = calculate_order_totals(subtotal)

    return {
        "cart": cart,
        "products": cart_products,
        "subtotal": subtotal,
        "shipping": shipping,
        "discount": discount,
        "grand_total": grand_total,
    }


@app.route("/cart")
def cart():
    summary = get_cart_summary()
    return render_template(
        "cart.html",
        products=[item["product"] for item in summary["products"]],
        cart=summary["cart"],
        total=summary["subtotal"],
        subtotal=summary["subtotal"],
        shipping=summary["shipping"],
        discount=summary["discount"],
        grand_total=summary["grand_total"],
        cart_items=summary["products"],
    )


def _render_checkout_page(summary, payment_settings, current_user, form_data=None):
    """Renders checkout.html with consistent server-computed cart summary context."""
    return render_template(
        "checkout.html",
        products=[item["product"] for item in summary["products"]],
        cart=summary["cart"],
        subtotal=summary["subtotal"],
        shipping=summary["shipping"],
        discount=summary["discount"],
        grand_total=summary["grand_total"],
        cart_items=summary["products"],
        form_data={} if form_data is None else form_data,
        current_user=current_user,
        payment_settings=payment_settings,
    )


@app.route("/checkout", methods=["GET", "POST"])
def checkout():
    if "user_id" not in session:
        flash("Please login before accessing checkout.", "danger")
        return redirect(url_for("login"))

    current_user = get_current_user()
    summary = get_cart_summary()
    payment_settings = PaymentSetting.get_settings()

    if not summary["products"]:
        flash("Your cart is empty. Please add products before checking out.", "warning")
        return redirect(url_for("cart"))

    if request.method == "POST":
        full_name = request.form.get("full_name", "").strip()
        email = request.form.get("email", "").strip()
        phone = request.form.get("phone", "").strip()
        address = request.form.get("address", "").strip()
        city = request.form.get("city", "").strip()
        state = request.form.get("state", "").strip()
        pin = request.form.get("pin", "").strip()
        payment_method_raw = request.form.get("payment_method", "upi" if payment_settings.is_upi_enabled else "cod").strip()
        payment_reference = request.form.get("payment_reference", "").strip()

        # Validate required shipping fields
        if not full_name or not phone or not address or not city or not state or not pin:
            flash("Please fill in all required shipping and delivery fields.", "danger")
            return _render_checkout_page(summary, payment_settings, current_user, form_data=request.form)

        # Validate enabled payment methods server-side
        if not payment_settings.is_upi_enabled and not payment_settings.is_cod_enabled:
            flash("No payment methods are currently enabled. Please contact support.", "danger")
            return _render_checkout_page(summary, payment_settings, current_user, form_data=request.form)

        pm_lower = payment_method_raw.lower()
        if pm_lower == "upi":
            if not payment_settings.is_upi_enabled:
                flash("UPI payment is currently disabled. Please select an enabled payment method.", "danger")
                return _render_checkout_page(summary, payment_settings, current_user, form_data=request.form)
            payment_method = "UPI"
            payment_status = "Verification Required"
        elif pm_lower in ("cod", "cash on delivery"):
            if not payment_settings.is_cod_enabled:
                flash("Cash on Delivery is currently disabled. Please select an enabled payment method.", "danger")
                return _render_checkout_page(summary, payment_settings, current_user, form_data=request.form)
            payment_method = "Cash on Delivery"
            payment_status = "Pending"
        else:
            flash("Invalid payment method selected.", "danger")
            return _render_checkout_page(summary, payment_settings, current_user, form_data=request.form)

        # Validate payment screenshot upload in memory before any storage write
        saved_screenshot = None
        screenshot_file = request.files.get("payment_screenshot")
        has_valid_upi_screenshot = False
        if screenshot_file and screenshot_file.filename:
            if not is_valid_image_upload(screenshot_file):
                flash("Invalid screenshot image format. Please upload a valid PNG, JPG, JPEG, or WebP image.", "danger")
                return _render_checkout_page(summary, payment_settings, current_user, form_data=request.form)
            if payment_method == "UPI":
                has_valid_upi_screenshot = True

        # Atomic Transaction for Stock Reservation, Order Creation & Fulfillment Snapshot
        try:
            cart_dict = get_effective_cart(current_user)
            if not cart_dict:
                flash("Your cart is empty.", "warning")
                return redirect(url_for("cart"))

            items_to_create = []
            verified_subtotal = 0.0

            # Deterministic product ID ordering minimizes lock-order deadlocks on PostgreSQL
            parsed_cart_items = sorted(
                (
                    (int(pid_str), int(qty_val))
                    for pid_str, qty_val in list(cart_dict.items())
                    if str(pid_str).isdigit()
                ),
                key=lambda pair: pair[0],
            )

            # 1. Atomically reserve stock and calculate verified totals server-side
            for pid, quantity in parsed_cart_items:
                if quantity <= 0:
                    continue

                product = Product.query.execution_options(populate_existing=True).filter_by(id=pid).first()

                if not product or not product.is_active:
                    db.session.rollback()
                    flash(f"A product in your cart ('{product.name if product else 'Item'}') is no longer available. Please review your cart.", "danger")
                    return redirect(url_for("cart"))

                if (product.stock or 0) < quantity:
                    db.session.rollback()
                    flash(f"Insufficient stock available for '{product.name}'. Available: {product.stock}, requested: {quantity}.", "danger")
                    return redirect(url_for("cart"))

                if not reserve_product_stock(pid, quantity):
                    db.session.rollback()
                    latest = Product.query.execution_options(populate_existing=True).filter_by(id=pid).first()
                    if not latest or not latest.is_active:
                        flash(f"A product in your cart ('{product.name}') is no longer available. Please review your cart.", "danger")
                    else:
                        flash(f"Insufficient stock available for '{latest.name}'. Available: {latest.stock}, requested: {quantity}.", "danger")
                    return redirect(url_for("cart"))

                item_subtotal = product.price * quantity
                verified_subtotal += item_subtotal

                items_to_create.append({
                    "product": product,
                    "quantity": quantity,
                    "unit_price": product.price,
                    "item_subtotal": item_subtotal,
                })

            if not items_to_create:
                db.session.rollback()
                flash("Your cart is empty.", "warning")
                return redirect(url_for("cart"))

            # Enforce UPI payment proof (UTR or valid screenshot) before order creation/upload
            if payment_method == "UPI" and not payment_reference and not has_valid_upi_screenshot:
                db.session.rollback()
                flash(
                    "For UPI payments, please enter your UPI Transaction ID / UTR or upload a payment screenshot.",
                    "danger",
                )
                return _render_checkout_page(summary, payment_settings, current_user, form_data=request.form)

            # Calculate server-side verified totals via single source of truth
            verified_shipping, verified_discount, verified_grand_total = calculate_order_totals(verified_subtotal)

            # 2. Create Order
            order = Order(
                user_id=session["user_id"],
                order_number="ZACH-" + uuid.uuid4().hex[:8].upper(),
                total_amount=verified_grand_total,
                status="Pending",
                shipping_full_name=full_name,
                shipping_email=email if email else (current_user.email if current_user else None),
                shipping_phone=phone,
                shipping_address=address,
                shipping_city=city,
                shipping_state=state,
                shipping_pin=pin,
                payment_method=payment_method,
                payment_status=payment_status,
                payment_reference=(payment_reference or None) if payment_method == "UPI" else None,
                payment_screenshot=None,
            )

            db.session.add(order)
            db.session.flush()

            # 3. Create OrderItems & Fulfillment Snapshots (stock already atomically reserved)
            for item_info in items_to_create:
                prod = item_info["product"]
                qty = item_info["quantity"]

                order_item = OrderItem(
                    order_id=order.id,
                    product_id=prod.id,
                    product_name=prod.name,
                    product_image=prod.image,
                    quantity=qty,
                    unit_price=item_info["unit_price"],
                    total_price=item_info["item_subtotal"],
                )
                db.session.add(order_item)

                # Snapshot supplier information for historical tracking & fulfillment
                fulfillment = OrderFulfillment(
                    order=order,
                    order_item=order_item,
                    product_name=prod.name,
                    supplier=prod.source_platform or "Meesho",
                    supplier_product_url=prod.source_product_url,
                    supplier_unit_cost=prod.source_price,
                    fulfillment_status="Not Ordered",
                )
                db.session.add(fulfillment)

            # Store validated screenshot only after all order validations and reservations pass
            if has_valid_upi_screenshot and screenshot_file:
                saved_screenshot = upload_image_asset(screenshot_file, "payment")
                order.payment_screenshot = saved_screenshot

            # Clear persisted DB cart atomically inside checkout transaction
            if current_user:
                CartItem.query.filter_by(user_id=current_user.id).delete()

            # 4. Commit atomic transaction
            db.session.commit()

            # 5. Clear only user's session cart cache on success
            _sync_session_cart({}, user_id=current_user.id if current_user else None)

            flash("🎉 Order placed successfully!", "success")
            return redirect(url_for("order_success", order_id=order.id))

        except Exception as e:
            db.session.rollback()
            delete_uploaded_asset(saved_screenshot, "payment")
            print(f"Checkout transaction error: {e}")
            flash("An unexpected error occurred while placing your order. Please try again.", "danger")
            return redirect(url_for("checkout"))

    return _render_checkout_page(summary, payment_settings, current_user)


@app.route("/order-success/<int:order_id>")
def order_success(order_id):
    if "user_id" not in session:
        flash("Please login to view your order confirmation.", "danger")
        return redirect(url_for("login"))

    order = Order.query.filter_by(id=order_id, user_id=session["user_id"]).first_or_404()
    items_subtotal = sum((item.total_price or 0.0) for item in order.items)
    _, _, expected_zero_shipping_total = calculate_order_totals(items_subtotal)
    is_free_shipping_order = (
        bool(order.items)
        and abs((order.total_amount or 0.0) - expected_zero_shipping_total) < 0.01
    )
    return render_template(
        "order_success.html",
        order=order,
        is_free_shipping_order=is_free_shipping_order,
    )


@app.route("/orders")
def orders():
    if "user_id" not in session:
        flash("Please login first.", "danger")
        return redirect(url_for("login"))

    all_user_orders = Order.query.filter_by(
        user_id=session["user_id"]
    ).order_by(Order.created_at.desc()).all()

    # Calculate customer summary metrics
    total_orders_count = len(all_user_orders)
    processing_count = sum(1 for o in all_user_orders if o.status in ["Processing", "Confirmed", "Packed", "Pending"])
    delivered_count = sum(1 for o in all_user_orders if o.status == "Delivered")

    # Server-side search and status filter
    search_q = request.args.get("q", "").strip()
    status_filter = request.args.get("status", "").strip()

    filtered_orders = all_user_orders
    if search_q:
        q_lower = search_q.lower()
        filtered_orders = [
            o for o in filtered_orders
            if q_lower in (o.order_number or "").lower()
            or any(q_lower in (item.product_name or "").lower() for item in o.items)
        ]
    if status_filter and status_filter.lower() != "all":
        filtered_orders = [
            o for o in filtered_orders
            if (o.status or "").lower() == status_filter.lower()
        ]

    return render_template(
        "orders.html",
        orders=filtered_orders,
        all_orders=all_user_orders,
        total_orders_count=total_orders_count,
        processing_count=processing_count,
        delivered_count=delivered_count,
        search_q=search_q,
        status_filter=status_filter
    )


@app.route("/order/<int:order_id>")
@app.route("/order_details/<int:order_id>")
def order_details(order_id):
    if "user_id" not in session:
        flash("Please login first.", "danger")
        return redirect(url_for("login"))

    order = Order.query.filter_by(
        id=order_id,
        user_id=session["user_id"]
    ).first_or_404()

    return render_template(
        "order_detials.html",
        order=order
    )


@app.route("/add_to_cart/<int:product_id>", methods=["POST"])
def add_to_cart(product_id):
    product = Product.query.get_or_404(product_id)

    if not product.is_active:
        flash(f"'{product.name}' is currently unavailable.", "danger")
        return redirect(request.referrer or url_for("products"))

    if product.stock <= 0:
        flash(f"'{product.name}' is currently out of stock.", "danger")
        return redirect(request.referrer or url_for("products"))

    qty_raw = request.form.get("quantity", "1").strip()
    try:
        quantity = int(qty_raw)
        if quantity <= 0:
            flash("Quantity must be at least 1.", "danger")
            return redirect(request.referrer or url_for("product_detail", id=product_id))
    except (ValueError, TypeError):
        flash("Invalid quantity specified.", "danger")
        return redirect(request.referrer or url_for("product_detail", id=product_id))

    current_user = get_current_user()
    pid_str = str(product_id)

    if current_user:
        _ensure_user_db_cart_synced(current_user.id)
        existing = CartItem.query.filter_by(user_id=current_user.id, product_id=product_id).first()
        current_qty = existing.quantity if existing else 0
        if current_qty + quantity > product.stock:
            flash(f"Cannot add more units. Only {product.stock} available in stock for '{product.name}'.", "warning")
            return redirect(request.referrer or url_for("product_detail", id=product_id))
        if existing:
            existing.quantity = current_qty + quantity
        else:
            db.session.add(CartItem(user_id=current_user.id, product_id=product_id, quantity=quantity))
        db.session.commit()
        _sync_session_cart(_get_db_cart_dict(current_user.id), user_id=current_user.id)
    else:
        cart = _normalize_cart_dict(session.get("cart", {}))
        current_qty = cart.get(pid_str, 0)

        if current_qty + quantity > product.stock:
            flash(f"Cannot add more units. Only {product.stock} available in stock for '{product.name}'.", "warning")
            return redirect(request.referrer or url_for("product_detail", id=product_id))

        cart[pid_str] = current_qty + quantity
        _sync_session_cart(cart, user_id=None)

    flash(f"Added {quantity} × '{product.name}' to your cart.", "success")

    if request.form.get("buy_now") == "1":
        return redirect(url_for("checkout"))

    return redirect(request.referrer or url_for("cart"))


@app.route("/remove_from_cart/<int:product_id>", methods=["POST"])
def remove_from_cart(product_id):
    current_user = get_current_user()
    pid_str = str(product_id)

    if current_user:
        _ensure_user_db_cart_synced(current_user.id)
        deleted = CartItem.query.filter_by(user_id=current_user.id, product_id=product_id).delete()
        if deleted:
            db.session.commit()
            _sync_session_cart(_get_db_cart_dict(current_user.id), user_id=current_user.id)
            flash("Item removed from cart.", "info")
    else:
        cart = _normalize_cart_dict(session.get("cart", {}))
        if pid_str in cart:
            del cart[pid_str]
            _sync_session_cart(cart, user_id=None)
            flash("Item removed from cart.", "info")

    return redirect(url_for("cart"))


@app.route("/increase_quantity/<int:product_id>", methods=["POST"])
def increase_quantity(product_id):
    product = Product.query.get_or_404(product_id)
    if not product.is_active:
        flash(f"'{product.name}' is currently unavailable.", "danger")
        return redirect(url_for("cart"))

    current_user = get_current_user()
    pid_str = str(product_id)

    if current_user:
        _ensure_user_db_cart_synced(current_user.id)
        item = CartItem.query.filter_by(user_id=current_user.id, product_id=product_id).first()
        if item:
            if item.quantity >= product.stock:
                flash(f"Maximum available stock ({product.stock}) reached for '{product.name}'.", "warning")
            else:
                item.quantity += 1
                db.session.commit()
                _sync_session_cart(_get_db_cart_dict(current_user.id), user_id=current_user.id)
    else:
        cart = _normalize_cart_dict(session.get("cart", {}))
        if pid_str in cart:
            current_qty = cart[pid_str]
            if current_qty >= product.stock:
                flash(f"Maximum available stock ({product.stock}) reached for '{product.name}'.", "warning")
            else:
                cart[pid_str] = current_qty + 1
                _sync_session_cart(cart, user_id=None)

    return redirect(url_for("cart"))


@app.route("/decrease_quantity/<int:product_id>", methods=["POST"])
def decrease_quantity(product_id):
    current_user = get_current_user()
    pid_str = str(product_id)

    if current_user:
        _ensure_user_db_cart_synced(current_user.id)
        item = CartItem.query.filter_by(user_id=current_user.id, product_id=product_id).first()
        if item:
            if item.quantity > 1:
                item.quantity -= 1
            else:
                db.session.delete(item)
            db.session.commit()
            _sync_session_cart(_get_db_cart_dict(current_user.id), user_id=current_user.id)
    else:
        cart = _normalize_cart_dict(session.get("cart", {}))
        if pid_str in cart:
            if cart[pid_str] > 1:
                cart[pid_str] -= 1
            else:
                del cart[pid_str]
            _sync_session_cart(cart, user_id=None)

    return redirect(url_for("cart"))
@app.route("/admin/product/<int:id>/delete", methods=["POST"])
@app.route("/delete_product/<int:id>", methods=["POST"])
@admin_required
def delete_product(id):
    product = Product.query.get_or_404(id)
    product_name = product.name

    # Safely detach product from historical order items so orders & stats remain valid
    OrderItem.query.filter_by(product_id=id).update({"product_id": None})

    # Remove any wishlist or persistent cart entries referencing this product
    Wishlist.query.filter_by(product_id=id).delete()
    CartItem.query.filter_by(product_id=id).delete()

    db.session.delete(product)
    db.session.commit()

    flash(f"Product '{product_name}' was deleted successfully.", "success")
    return redirect(request.referrer or url_for("admin_products"))


@app.route("/admin/product/<int:id>/toggle-status", methods=["POST"])
@admin_required
def admin_toggle_product_status(id):
    product = Product.query.get_or_404(id)
    product.is_active = not product.is_active
    db.session.commit()
    status_label = "Activated" if product.is_active else "Deactivated"
    flash(f"Product '{product.name}' has been {status_label.lower()} successfully.", "success")
    return redirect(request.referrer or url_for("admin_products"))


@app.route("/admin/product/<int:id>/edit", methods=["GET", "POST"])
@app.route("/edit_product/<int:id>", methods=["GET", "POST"])
@admin_required
def edit_product(id):
    product = Product.query.get_or_404(id)
    all_products = Product.query.all()
    categories = sorted({p.category for p in all_products if p.category})

    if request.method == "POST":
        name = request.form.get("name", "").strip()
        category = request.form.get("category", "").strip()
        image = request.form.get("image", "").strip()
        description = request.form.get("description", "").strip()
        price_raw = request.form.get("price", "").strip()
        stock_raw = request.form.get("stock", "").strip()
        source_platform = request.form.get("source_platform", "Meesho").strip() or "Meesho"
        source_product_url = request.form.get("source_product_url", "").strip()
        source_price_raw = request.form.get("source_price", "").strip()
        is_active = request.form.get("is_active") in ("1", "true", "True", "on", True, 1)

        product_image_file = request.files.get("product_image_file")
        if product_image_file and product_image_file.filename:
            if not is_valid_image_upload(product_image_file):
                flash("Invalid product image file. Please upload a valid PNG, JPG, JPEG, or WebP image.", "danger")
                return render_template("edit_product.html", product=product, categories=categories, form_data=request.form)
            image = upload_image_asset(product_image_file, "product")

        if not name or not category or not image or not description:
            flash("Please fill in all required product fields.", "danger")
            return render_template("edit_product.html", product=product, categories=categories, form_data=request.form)

        length_error = validate_product_field_lengths(name, category, source_platform, image)
        if length_error:
            flash(length_error, "danger")
            return render_template("edit_product.html", product=product, categories=categories, form_data=request.form)

        try:
            price = float(price_raw)
            if price <= 0:
                flash("Price must be greater than 0.", "danger")
                return render_template("edit_product.html", product=product, categories=categories, form_data=request.form)
        except ValueError:
            flash("Please enter a valid numeric selling price.", "danger")
            return render_template("edit_product.html", product=product, categories=categories, form_data=request.form)

        try:
            stock = int(stock_raw)
            if stock < 0:
                flash("Stock quantity cannot be negative.", "danger")
                return render_template("edit_product.html", product=product, categories=categories, form_data=request.form)
        except ValueError:
            flash("Please enter a valid numeric stock quantity.", "danger")
            return render_template("edit_product.html", product=product, categories=categories, form_data=request.form)

        source_price = None
        if source_price_raw != "":
            try:
                source_price = float(source_price_raw)
                if source_price < 0:
                    flash("Source price cannot be negative.", "danger")
                    return render_template("edit_product.html", product=product, categories=categories, form_data=request.form)
            except ValueError:
                flash("Please enter a valid numeric source price.", "danger")
                return render_template("edit_product.html", product=product, categories=categories, form_data=request.form)

        if source_product_url and not (source_product_url.startswith("http://") or source_product_url.startswith("https://")):
            flash("Source product URL must start with http:// or https://", "danger")
            return render_template("edit_product.html", product=product, categories=categories, form_data=request.form)

        product.name = name
        product.price = price
        product.image = image
        product.category = category
        product.description = description
        product.stock = stock
        product.source_platform = source_platform
        product.source_product_url = source_product_url or None
        product.source_price = source_price
        product.is_active = is_active

        try:
            db.session.commit()
        except SQLAlchemyError as e:
            db.session.rollback()
            print(f"Admin edit product error: {e}")
            flash("Could not update product due to a database error. Please check your inputs and try again.", "danger")
            return render_template("edit_product.html", product=product, categories=categories, form_data=request.form)

        flash(f"Product '{product.name}' updated successfully!", "success")
        return redirect(url_for("admin_products"))

    return render_template("edit_product.html", product=product, categories=categories)

@app.route("/clear_cart", methods=["POST"])
def clear_cart():
    current_user = get_current_user()
    if current_user:
        CartItem.query.filter_by(user_id=current_user.id).delete()
        db.session.commit()
        session.pop("cart", None)
        session["cart_user_id"] = current_user.id
        session["_synced_db_cart"] = {}
        session.modified = True
    else:
        session.pop("cart", None)
        session.pop("cart_user_id", None)
        session.pop("_synced_db_cart", None)
        session.modified = True
    flash("Your cart has been cleared.", "info")
    return redirect(request.referrer or url_for("cart"))


@app.cli.command("bootstrap")
@click.option(
    "--seed-products/--no-seed-products",
    default=None,
    help="Explicitly enable or skip seeding sample products (default: local dev only, skipped in production).",
)
def bootstrap_cli(seed_products):
    """Idempotently initialize payment settings, optional env admin, and (in local dev only) sample products."""
    in_prod = is_production_env()
    try:
        ensure_default_admins(raise_on_error=in_prod)
        if in_prod and not User.query.filter_by(is_admin=True).first():
            raise RuntimeError(
                "No administrator account exists. Configure ADMIN_EMAIL and ADMIN_PASSWORD before running production bootstrap."
            )
    except Exception as exc:
        raise click.ClickException(str(exc)) from exc

    PaymentSetting.get_settings()
    do_seed = should_seed_default_products() if seed_products is None else bool(seed_products)
    if do_seed:
        seed_default_products()
        click.echo("Zachify bootstrap completed (with local default product check).")
    else:
        click.echo("Zachify bootstrap completed (sample product seeding skipped; starting with empty catalogue).")


@app.cli.command("make-admin")
@click.argument("email")
def make_admin_cli(email):
    """Grant administrator privileges to an existing user by email."""
    migrate_sqlite_schema()
    user = User.query.filter(User.email.ilike(email.strip())).first()
    if not user:
        click.echo(f"Error: User with email '{email}' not found.")
        return
    user.is_admin = True
    db.session.commit()
    click.echo(f"Success: User '{user.username}' ({user.email}) is now an administrator.")


@app.cli.command("set-password")
@click.argument("email")
@click.argument("new_password")
def set_password_cli(email, new_password):
    """Set or reset password for an existing user by email."""
    migrate_sqlite_schema()
    user = User.query.filter(User.email.ilike(email.strip())).first()
    if not user:
        click.echo(f"Error: User with email '{email}' not found.")
        return
    user.password = generate_password_hash(new_password)
    db.session.commit()
    click.echo(f"Success: Password updated successfully for '{user.username}' ({user.email}).")


if __name__ == "__main__":
    with app.app_context():
        db.create_all()
        migrate_sqlite_schema()
        ensure_default_admins()
        PaymentSetting.get_settings()
        if should_seed_default_products():
            seed_default_products()
    debug_mode = os.environ.get("FLASK_DEBUG", "0").lower() in ("1", "true", "yes")
    app.run(debug=debug_mode)
