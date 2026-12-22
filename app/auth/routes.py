# Copyright Greybard Diagnostic and Design. AGPL-3.0 with an attribution term: see NOTICE.
import hashlib
import numbers
import secrets
import time
from functools import cache
from urllib.parse import urlsplit

from flask import (
    Blueprint,
    current_app,
    flash,
    redirect,
    render_template,
    request,
    session,
    url_for,
)
from flask_login import current_user, login_user, logout_user
from sqlalchemy import select
from werkzeug.security import check_password_hash, generate_password_hash

from app.actor import set_actor
from app.auth import totp
from app.auth.decorators import ALL_ROLES, requires_role
from app.auth.forms import EmptyForm, LoginForm, PasswordChangeForm, ThemeForm, TotpForm
from app.extensions import client_ip, db, limiter, login_manager
from app.models import CalendarFeed, User
from app.settings_store import get_settings
from app.timeutil import utcnow

bp = Blueprint("auth", __name__)

LOGIN_LIMIT = "5 per minute;20 per hour"
# Per account as well as per address: an attacker with many addresses still gets few tries
# at one username, and few at one user's codes once past the password.
ACCOUNT_LIMIT = "30 per hour"
CODE_LIMIT = "5 per minute;10 per hour;30 per day"
PENDING_TTL = 300  # seconds between the password step and the code step


def _login_account():
    return "login:" + (request.form.get("username") or "").strip().lower()


def _code_account():
    pending = session.get("pending_login") or {}
    return f"code:{pending.get('uid')}"


@login_manager.user_loader
def load_user(ident):
    uid, _, version = ident.partition(":")
    if not uid.isdigit() or not version.isdigit():
        return None
    user = db.session.get(User, int(uid))
    if user is None or not user.active or user.session_version != int(version):
        return None
    # A hard limit from sign-in: the cookie's own lifetime is renewed by every request, so
    # alone it is only an idle timeout and a copied cookie in steady use never expires.
    started = session.get("signed_in_at")
    limit = current_app.config["PERMANENT_SESSION_LIFETIME"].total_seconds()
    if not isinstance(started, numbers.Real) or not 0 <= time.time() - started <= limit:
        return None
    set_actor(user.id)
    return user


@cache
def _dummy_hash():
    return generate_password_hash("timing-equalizer-not-a-real-password", method="scrypt")


def is_local_path(target):
    """A path on this site, safe to redirect to: no scheme or host (urlsplit drops tabs and
    newlines first, as browsers do), not protocol-relative, and no backslash or control
    character a browser might read as "//"."""
    if not target or not target.startswith("/") or target.startswith("//"):
        return False
    if "\\" in target or any(ord(c) < 0x20 or ord(c) == 0x7f for c in target):
        return False
    parts = urlsplit(target)
    return not parts.scheme and not parts.netloc


def safe_next(target):
    """Only same-site paths; anything else goes to the dashboard."""
    return target if is_local_path(target) else url_for("dashboard.index")


def needs_2fa(user):
    """Owners must use 2FA; so must everyone once Settings → Users says so."""
    return user.role == "owner" or get_settings().require_2fa_all


def complete_login(user):
    session.clear()
    login_user(user)
    session.permanent = True
    session["signed_in_at"] = time.time()
    set_actor(user.id)
    user.last_login_at = utcnow()
    db.session.commit()


@bp.route("/login", methods=["GET", "POST"])
@limiter.limit(LOGIN_LIMIT, methods=["POST"])
@limiter.limit(ACCOUNT_LIMIT, methods=["POST"], key_func=_login_account)
def login():
    if current_user.is_authenticated:
        return redirect(url_for("dashboard.index"))
    form = LoginForm()
    if form.validate_on_submit():
        username = form.username.data.strip().lower()
        user = db.session.scalar(select(User).where(User.username == username))
        if user is None:
            check_password_hash(_dummy_hash(), form.password.data)
            ok = False
        else:
            ok = user.check_password(form.password.data) and user.active
        if ok:
            target = request.args.get("next")
            if user.totp_enabled:
                session.clear()
                session["pending_login"] = {
                    "uid": user.id, "ver": user.session_version, "at": time.time(), "next": target,
                }
                return redirect(url_for("auth.login_totp"))
            complete_login(user)
            return redirect(safe_next(target))
        current_app.logger.warning("sign-in: wrong password for %r from %s", username,
                                   client_ip())
        flash("Wrong username or password.", "error")
    return render_template("auth/login.html", form=form)


@bp.route("/login/totp", methods=["GET", "POST"])
@limiter.limit(LOGIN_LIMIT, methods=["POST"])
@limiter.limit(CODE_LIMIT, methods=["POST"], key_func=_code_account)
def login_totp():
    pending = session.get("pending_login")
    if not pending or time.time() - pending.get("at", 0) > PENDING_TTL:
        session.pop("pending_login", None)
        flash("Sign in with your password first.", "error")
        return redirect(url_for("auth.login"))
    form = TotpForm()
    if form.validate_on_submit():
        # Row lock: two requests racing with the same code can't both pass.
        user = db.session.get(User, pending["uid"], with_for_update=True)
        if user and user.active and user.totp_enabled and user.session_version == pending["ver"]:
            step = totp.matching_step(user.totp_secret, form.code.data, user.totp_last_step)
            if step is not None:
                user.totp_last_step = step
                complete_login(user)
                return redirect(safe_next(pending.get("next")))
        db.session.rollback()
        current_app.logger.warning("sign-in: wrong code for user %s from %s", pending.get("uid"),
                                   client_ip())
        flash("That code didn't work. Codes change every 30 seconds and work once.", "error")
    return render_template("auth/login_totp.html", form=form)


@bp.route("/logout", methods=["POST"])
@requires_role(*ALL_ROLES)
def logout():
    if EmptyForm().validate_on_submit():
        # Every device, not only this one (owner, 2026-10-27): a phone left signed in
        # somewhere is signed out too, and the calendar link ends with the sessions.
        current_user.end_sessions()
        db.session.commit()
        logout_user()
        session.clear()
    return redirect(url_for("auth.login"))


@bp.route("/account")
@requires_role(*ALL_ROLES)
def account():
    return render_account()


def render_account(form=None, code=200, **extra):
    return render_template("auth/account.html", form=form or PasswordChangeForm(),
                           logout_form=EmptyForm(), feed=live_feed(),
                           theme_form=ThemeForm(desk_theme=current_user.desk_theme),
                           **extra), code


@bp.route("/account/theme", methods=["POST"])
@requires_role(*ALL_ROLES)
def theme():
    """The desktop look, per person. Phones are always synthwave."""
    form = ThemeForm()
    if form.validate_on_submit():
        current_user.desk_theme = form.desk_theme.data
        db.session.commit()
        flash("Desktop look saved.", "ok")
    return redirect(url_for("auth.account") + "#look")


def live_feed():
    return db.session.scalar(select(CalendarFeed).where(CalendarFeed.user_id == current_user.id,
                                                        CalendarFeed.revoked_at.is_(None)))


@bp.route("/account/calendar", methods=["POST"])
@requires_role(*ALL_ROLES)
@limiter.limit("5 per minute")
def calendar_link():
    """A new private calendar feed URL, shown once; the old one stops working."""
    if not EmptyForm().validate_on_submit():
        return redirect(url_for("auth.account"))
    old = live_feed()
    if old is not None:
        old.revoked_at = utcnow()
        db.session.flush()
    token = secrets.token_urlsafe(32)
    db.session.add(CalendarFeed(user_id=current_user.id,
                                token_sha256=hashlib.sha256(token.encode()).hexdigest()))
    db.session.commit()
    url = current_app.config["SHOP_BASE_URL"] + url_for("public.calendar_feed", token=token)
    return render_account(feed_url=url)


@bp.route("/account/password", methods=["POST"])
@requires_role(*ALL_ROLES)
@limiter.limit("5 per minute")
def change_password():
    user = current_user._get_current_object()
    form = PasswordChangeForm()
    if form.validate_on_submit():
        if not user.check_password(form.current_password.data):
            flash("Current password is wrong.", "error")
        else:
            user.set_password(form.new_password.data)
            user.end_sessions()
            db.session.commit()
            login_user(user)  # this session carries the new version; all others end
            flash("Password changed. Other sessions are signed out.", "ok")
            return redirect(url_for("auth.account"))
    for errors in form.errors.values():
        for error in errors:
            flash(error, "error")
    return render_account(form, 400)


@bp.route("/account/2fa", methods=["GET", "POST"])
@requires_role(*ALL_ROLES)
def totp_setup():
    user = current_user._get_current_object()
    if user.totp_enabled:
        return render_template("auth/totp_setup.html", enabled=True)
    if not user.totp_secret:
        # Pending until a code confirms it; totp_enabled_at stays NULL until then.
        user.totp_secret = totp.new_secret()
        db.session.commit()
    form = TotpForm()
    if form.validate_on_submit():
        step = totp.matching_step(user.totp_secret, form.code.data)
        if step is not None:
            user.totp_enabled_at = utcnow()
            user.totp_last_step = step
            db.session.commit()
            flash("Two-factor sign-in is on.", "ok")
            return redirect(url_for("dashboard.index"))
        flash("That code didn't match. Check the phone's clock and try the next code.", "error")
    issuer = get_settings().business_name
    uri = totp.provisioning_uri(user.totp_secret, user.username, issuer)
    return render_template(
        "auth/totp_setup.html", enabled=False, form=form, qr=totp.qr_svg(uri),
        required=needs_2fa(user),
        secret=totp.grouped(user.totp_secret), otpauth_uri=uri,
    )
