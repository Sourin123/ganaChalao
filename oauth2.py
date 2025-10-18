import os
import secrets
import hashlib
import base64
from urllib.parse import urlencode
import requests
from flask import Flask, session, redirect, request, jsonify, abort

# oauth2.py
#
# Minimal Flask app that performs Discord OAuth2 (authorization_code) with optional PKCE,
# verifies the redirect (state), exchanges the code for tokens, and fetches the user's info.
#
# Requirements:
#   pip install flask requests
#
# Set environment variables:
#   DISCORD_CLIENT_ID, DISCORD_CLIENT_SECRET (if not using PKCE), REDIRECT_URI, FLASK_SECRET_KEY
#
# Use /login to start auth and /callback as the redirect URI.



DISCORD_AUTHORIZE = "https://discord.com/api/oauth2/authorize"
DISCORD_TOKEN = "https://discord.com/api/oauth2/token"
DISCORD_ME = "https://discord.com/api/users/@me"

CLIENT_ID = os.getenv("DISCORD_CLIENT_ID") or "<YOUR_CLIENT_ID>"
CLIENT_SECRET = os.getenv("DISCORD_CLIENT_SECRET") or None  # optional if using PKCE
REDIRECT_URI = os.getenv("REDIRECT_URI") or "http://localhost:5000/callback"
SCOPE = os.getenv("DISCORD_SCOPE") or "identify email"

USE_PKCE = True  # set False if you prefer using client_secret (not recommended for public clients)

app = Flask(__name__)
app.secret_key = os.getenv("FLASK_SECRET_KEY") or secrets.token_urlsafe(32)


def _generate_pkce_pair():
    # code_verifier: 43-128 chars
    verifier = base64.urlsafe_b64encode(secrets.token_bytes(32)).rstrip(b"=").decode("ascii")
    # code_challenge = BASE64URL(SHA256(verifier))
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    challenge = base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")
    return verifier, challenge


@app.route("/login")
def login():
    state = secrets.token_urlsafe(16)
    session["oauth_state"] = state

    params = {
        "response_type": "code",
        "client_id": CLIENT_ID,
        "scope": SCOPE,
        "redirect_uri": REDIRECT_URI,
        "state": state,
        # "prompt": "consent"   # optional
    }

    if USE_PKCE:
        verifier, challenge = _generate_pkce_pair()
        session["code_verifier"] = verifier
        params["code_challenge"] = challenge
        params["code_challenge_method"] = "S256"

    url = DISCORD_AUTHORIZE + "?" + urlencode(params)
    return redirect(url)


@app.route("/callback")
def callback():
    error = request.args.get("error")
    if error:
        return jsonify({"error": error}), 400

    state = request.args.get("state")
    code = request.args.get("code")
    if not state or not code:
        return jsonify({"error": "missing state or code"}), 400

    # Verify state to mitigate CSRF
    expected = session.get("oauth_state")
    if not expected or state != expected:
        return jsonify({"error": "invalid state"}), 400
    # state used, remove it
    session.pop("oauth_state", None)

    # Exchange code for token
    data = {
        "grant_type": "authorization_code",
        "code": code,
        "redirect_uri": REDIRECT_URI,
        "client_id": CLIENT_ID,
    }

    if USE_PKCE:
        verifier = session.get("code_verifier")
        if not verifier:
            return jsonify({"error": "missing PKCE verifier"}), 400
        data["code_verifier"] = verifier
        # when using PKCE, do NOT send client_secret
        session.pop("code_verifier", None)
    else:
        if not CLIENT_SECRET:
            return jsonify({"error": "server missing client secret"}), 500
        data["client_secret"] = CLIENT_SECRET

    headers = {"Content-Type": "application/x-www-form-urlencoded"}
    r = requests.post(DISCORD_TOKEN, data=data, headers=headers, timeout=10)
    if r.status_code != 200:
        return jsonify({"error": "token exchange failed", "details": r.text}), r.status_code

    token_resp = r.json()
    access_token = token_resp.get("access_token")
    if not access_token:
        return jsonify({"error": "no access token in response", "details": token_resp}), 400

    # Fetch user info
    h = {"Authorization": f"Bearer {access_token}"}
    me = requests.get(DISCORD_ME, headers=h, timeout=10)
    if me.status_code != 200:
        return jsonify({"error": "failed to fetch user", "details": me.text}), me.status_code

    user = me.json()

    # Successful verification and fetch. You can create a session, issue your own cookie/jwt, etc.
    # Here we return the token response and user info for demonstration.
    return jsonify({"token": token_resp, "user": user})


if __name__ == "__main__":
    # Debug only. Use a proper WSGI server in production.
    app.run(host="0.0.0.0", port=5000, debug=True)