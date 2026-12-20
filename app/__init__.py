# Copyright Greybard Diagnostic and Design. AGPL-3.0 with an attribution term: see NOTICE.
"""ArcadeTech Tracker (shop-hub): create_app() builds the Flask app."""

from pathlib import Path

from flask import Flask, redirect, render_template, request, session, url_for
from flask_login import current_user
from flask_wtf.csrf import CSRFError

from app import actor  # noqa: F401  (registers the after_begin listener)
from app.config import load_config
from app.extensions import csrf, db, limiter, login_manager, migrate

# The repository the footer credits (NOTICE: the attribution term under AGPL-3.0 section 7(b)).
# A template global, since templates reference nothing off-site (test_no_external_assets).
SOURCE_REPO = "https://github.com/digitalunconciousness/ArcadeTech-Tracker"

MIGRATIONS_DIR = Path(__file__).resolve().parent.parent / "migrations"

# Reachable without signing in. Everything else needs a login (and 2FA, from owners and,
# when Settings → Users says so, from everyone); every view outside this set must carry
# @requires_role (a test checks).
PUBLIC_ENDPOINTS = frozenset({
    "auth.login", "auth.login_totp", "health.healthz", "static",
    # the web app manifest (installing the app puts it in Android's share sheet)
    "partlinks.manifest",
    # customer links and calendar feeds (/d/...): token-only, see app/public/routes.py
    "public.estimate", "public.approve", "public.decline", "public.estimate_pdf",
    "public.signature", "public.accent_css", "public.calendar_feed", "public.invoice_pdf",
    "public.statement_pdf",
    "public.invoice_report", "public.invoice_receipt",
    # GATBOX picks a reachable address with it before it sends a token (contract v1)
    "api_v1.health",
})
# Reachable by someone who must enroll 2FA and hasn't yet.
ENROLLMENT_ENDPOINTS = frozenset({"auth.totp_setup", "auth.logout", "static"})

CSP = (
    "default-src 'self'; img-src 'self' data:; style-src 'self'; script-src 'self'; "
    "font-src 'self'; object-src 'none'; base-uri 'none'; frame-ancestors 'none'; "
    "form-action 'self'"
)


def create_app(overrides=None):
    app = Flask(__name__)
    app.config.update(load_config())
    if overrides:
        app.config.update(overrides)

    db.init_app(app)
    migrate.init_app(app, db, directory=str(MIGRATIONS_DIR), compare_type=True)
    csrf.init_app(app)
    limiter.init_app(app)
    login_manager.init_app(app)
    login_manager.login_view = "auth.login"
    login_manager.login_message = None

    from app import models  # noqa: F401
    from app.api_v1.routes import bp as api_v1_bp
    from app.assets.routes import bp as assets_bp
    from app.auth.routes import bp as auth_bp
    from app.bank.routes import bp as bank_bp
    from app.billing import desk  # noqa: F401  (bulk invoicing, statements)
    from app.billing.routes import bp as billing_bp
    from app.books.routes import bp as books_bp
    from app.customers.routes import bp as customers_bp
    from app.dashboard.routes import bp as dashboard_bp
    from app.estimates.routes import bp as estimates_bp
    from app.gatbox.routes import bp as traces_bp
    from app.health.routes import bp as health_bp
    from app.library.routes import bp as library_bp
    from app.lists.routes import bp as lists_bp
    from app.partlinks.routes import bp as partlinks_bp
    from app.parts.routes import bp as parts_bp
    from app.pricebook.routes import bp as pricebook_bp
    from app.public.routes import bp as public_bp
    from app.purchasing.routes import bp as purchasing_bp
    from app.reports.routes import bp as reports_bp
    from app.search.routes import bp as search_bp
    from app.settings import accounts, audit  # noqa: F401  (Settings → Accounts, Audit)
    from app.settings.routes import bp as settings_bp
    from app.work import planning  # noqa: F401  (the board and dispatch, on work_bp)
    from app.work.routes import bp as work_bp

    for bp in (auth_bp, dashboard_bp, health_bp, settings_bp, customers_bp, assets_bp, search_bp,
               pricebook_bp, parts_bp, partlinks_bp, purchasing_bp, work_bp, estimates_bp,
               billing_bp, books_bp, reports_bp, public_bp, api_v1_bp, traces_bp, lists_bp,
               bank_bp, library_bp):
        app.register_blueprint(bp)

    _register_hooks(app)
    return app


def is_api():
    """The GATBOX device API: its own auth (a token), JSON errors."""
    return request.path == "/api/v1" or request.path.startswith("/api/v1/")


def api_error(error):
    from flask import jsonify

    code = getattr(error, "code", None) or 500
    text = {404: "no such path", 405: "method not allowed", 429: "rate limited",
            500: "unhandled error"}.get(code) or getattr(error, "description", None) or "error"
    db.session.rollback()
    return jsonify(error=text), code


def _register_hooks(app):
    from app.auth.routes import needs_2fa
    from app.formatting import FILTERS
    from app.models.settings import DEFAULT_BUSINESS_NAME, ShopSetting
    from app.settings_store import get_settings
    from app.timeutil import localdt

    app.add_template_filter(localdt, "localdt")
    for name, fn in FILTERS.items():
        app.add_template_filter(fn, name)
    app.jinja_env.globals["SOURCE_REPO"] = SOURCE_REPO

    @app.context_processor
    def inject_roles():
        from app import nav
        from app.auth.decorators import COST_ROLES, EDIT_ROLES

        role = current_user.role if current_user.is_authenticated else None
        return {"can_edit": role in EDIT_ROLES, "can_see_costs": role in COST_ROLES,
                "is_owner": role == "owner", "nav_for": nav.current,
                "commands_for": nav.commands,
                # the desktop split pane asks for a record's content alone
                "partial": request.headers.get("X-Partial") == "1"}

    @app.context_processor
    def inject_timer():
        """The signed-in user's running timer, for the bar at the top of every page."""
        if not current_user.is_authenticated or request.endpoint == "static":
            return {}
        from sqlalchemy import select

        from app.models import TimeEntry, WoJob, WorkOrder

        try:
            row = db.session.execute(
                select(TimeEntry, WorkOrder.number)
                .join(WoJob, WoJob.id == TimeEntry.wo_job_id)
                .join(WorkOrder, WorkOrder.id == WoJob.work_order_id)
                .where(TimeEntry.user_id == current_user.id, TimeEntry.ended_at.is_(None))
            ).first()
        except Exception:  # an error page must render even with the database down
            db.session.rollback()
            return {}
        return {"running_timer": row}

    @app.context_processor
    def inject_shop():
        try:
            return {"shop": get_settings()}
        except Exception:  # an error page must render even with the database down
            db.session.rollback()
            return {"shop": ShopSetting(business_name=DEFAULT_BUSINESS_NAME)}

    @app.before_request
    def gate():
        endpoint = request.endpoint
        if endpoint in PUBLIC_ENDPOINTS or is_api():
            return None
        if not current_user.is_authenticated:
            if endpoint is None:
                return redirect(url_for("auth.login"))
            return login_manager.unauthorized()
        if not current_user.totp_enabled and endpoint not in ENROLLMENT_ENDPOINTS \
                and needs_2fa(current_user):
            return redirect(url_for("auth.totp_setup"))
        return None

    @app.after_request
    def security_headers(response):
        h = response.headers
        h.setdefault("Content-Security-Policy", CSP)
        h.setdefault("X-Content-Type-Options", "nosniff")
        h.setdefault("X-Frame-Options", "DENY")
        h.setdefault("Referrer-Policy", "same-origin")
        h.setdefault("Permissions-Policy", "camera=(), microphone=(), geolocation=()")
        h.setdefault("X-Robots-Tag", "noindex, nofollow")
        if request.endpoint != "static":
            h["Cache-Control"] = "no-store"
        return response

    @app.errorhandler(CSRFError)
    def csrf_rejected(error):
        """A form arrived without a valid token. Logged with the reason (which of the two
        Flask-WTF messages it was, and whether the session cookie came with the request),
        so an intermittent failure can be traced, and the user is told what to do."""
        app.logger.warning(
            "csrf rejected: %s; endpoint=%s; session_token=%s; session_cookie=%s; ua=%s",
            error.description, request.endpoint, "csrf_token" in session,
            "shop_session" in request.cookies, (request.headers.get("User-Agent") or "")[:120],
        )
        message = ("That form expired, so nothing was saved. Go back, reload the page and send "
                   "it again. If it keeps happening, sign out and sign back in.")
        return render_template("errors/error.html", code=400, message=message), 400

    @app.errorhandler(403)
    @app.errorhandler(404)
    @app.errorhandler(429)
    @app.errorhandler(500)
    def error_page(error):
        code = getattr(error, "code", 500)
        if is_api():
            return api_error(error)
        messages = {
            403: "Your role can't open this page.",
            404: "Nothing here.",
            429: "Too many attempts. Wait a minute and try again.",
            500: "Something broke. It's been logged.",
        }
        return render_template("errors/error.html", code=code, message=messages.get(code, "")), code

    @app.errorhandler(400)
    @app.errorhandler(401)
    @app.errorhandler(405)
    @app.errorhandler(413)
    @app.errorhandler(415)
    def plain_error(error):
        """JSON under /api/v1 (contract v1: every error is {"error": ...}); elsewhere
        Werkzeug's own page, as before."""
        return api_error(error) if is_api() else error
