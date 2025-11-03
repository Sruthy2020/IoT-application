# Admin login/logout UI backed by the master socket API (`login_user`).
# - Defines the `auth` Blueprint mounted at /auth
# - Renders a login form (GET /auth/login)
# - Handles login submission (POST /auth/login) using gateway.login_user
# - Stores minimal user info in session (id, name, role)
# - Handles logout (POST /auth/logout)

from flask import flash, redirect, render_template, request, session, url_for
from . import auth_bp
from ..gateway import login_user



@auth_bp.get("/login")
def ui_login():
    if session.get("uid"):
        return redirect(url_for("admin.dashboard"))
    return render_template("login.html")




@auth_bp.post("/login")
def login():
    email = (request.form.get("email") or "").strip().lower()
    password = request.form.get("password") or ""
    ok, msg, user = login_user(email, password)
    if not ok:
        flash(msg, "danger")
        return redirect(url_for("auth.ui_login"))

    session.clear()
    session["uid"] = user["id"]
    session["name"] = user["name"]
    session["role"] = user["role"]
    flash(msg, "success")
    return redirect(url_for("admin.dashboard"))




@auth_bp.post("/logout")
def logout():
    session.clear()
    flash("Signed out.", "success")
    return redirect(url_for("auth.ui_login"))
