import os, secrets, base64, re, json, html, urllib.parse, urllib.request
from datetime import datetime, timezone, date, timedelta
from decimal import Decimal, InvalidOperation
from io import BytesIO
from PIL import Image, ImageOps
from email.message import EmailMessage
from xml.sax.saxutils import escape
from flask import Flask, abort, flash, redirect, render_template, request, url_for, session, send_file, jsonify, get_flashed_messages as _flask_get_flashed_messages
from itsdangerous import URLSafeSerializer, URLSafeTimedSerializer, BadSignature, SignatureExpired
import hashlib
import qrcode
from functools import wraps
from urllib.parse import urlparse
from werkzeug.security import check_password_hash, generate_password_hash
from flask_sqlalchemy import SQLAlchemy
from flask_wtf.csrf import CSRFProtect, CSRFError, generate_csrf
from sqlalchemy import inspect, text, UniqueConstraint
from sqlalchemy.dialects.postgresql import BYTEA
from reportlab.lib.pagesizes import A4
from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer, Table, TableStyle
from reportlab.lib import colors
from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle

app = Flask(__name__)
secret_key = os.environ.get("SECRET_KEY", "").strip()
if not secret_key and (os.environ.get("RAILWAY_ENVIRONMENT") or os.environ.get("PORT")):
    raise RuntimeError("SECRET_KEY doit être configurée dans les variables Railway.")
app.config["SECRET_KEY"] = secret_key or secrets.token_hex(32)
url = os.environ.get("DATABASE_URL", "sqlite:///puna_dev.db")
if url.startswith("postgres://"): url = url.replace("postgres://", "postgresql://", 1)
app.config.update(SQLALCHEMY_DATABASE_URI=url, SQLALCHEMY_TRACK_MODIFICATIONS=False, MAX_CONTENT_LENGTH=55*1024*1024, SESSION_COOKIE_HTTPONLY=True, SESSION_COOKIE_SAMESITE="Lax", SESSION_COOKIE_SECURE=(os.environ.get("COOKIE_SECURE", "1" if os.environ.get("RAILWAY_ENVIRONMENT") else "0") == "1"), PERMANENT_SESSION_LIFETIME=__import__("datetime").timedelta(hours=8))
# Limit authenticated sessions independently of the rolling Flask cookie.
app.config.update(SESSION_IDLE_SECONDS=30 * 60, SESSION_ABSOLUTE_SECONDS=8 * 60 * 60)

def _start_authenticated_session():
    now = int(datetime.now(timezone.utc).timestamp())
    session["auth_started_at"] = now
    session["auth_last_activity_at"] = now
    session.permanent = True

@app.before_request
def enforce_authenticated_session_expiry():
    if not (session.get("admin_authenticated") or session.get("member_account_id")):
        return
    now = int(datetime.now(timezone.utc).timestamp())
    started = session.get("auth_started_at")
    last = session.get("auth_last_activity_at")
    if (not isinstance(started, int) or not isinstance(last, int)
            or not started <= last <= now
            or now - started >= app.config["SESSION_ABSOLUTE_SECONDS"]
            or now - last >= app.config["SESSION_IDLE_SECONDS"]):
        is_admin = bool(session.get("admin_authenticated"))
        selected_language = session.get("language", "fr")
        session.clear()
        session["language"] = selected_language
        if request.endpoint == "static" or request.path == "/health":
            return
        flash("Votre session a expiré. Veuillez vous reconnecter.", "error")
        if request.path.startswith("/api/") or request.is_json:
            return jsonify(error="session_expired"), 401
        return redirect(url_for("admin_login" if is_admin else "member_login"), code=303)
    if session.get("admin_user_id"):
        link=MemberDelegation.query.filter_by(admin_user_id=session["admin_user_id"]).first()
        if link:
            account=_current_member_account()
            if (not account or account.id!=link.account_id or account.must_change_password
                    or not _delegation_roles(link)):
                for key in ("admin_authenticated","admin_user_id","admin_role","admin_username"):
                    session.pop(key,None)
            else:
                session["admin_role"]="member_delegate"
    if request.endpoint != "static" and request.path != "/health" and not request.path.startswith("/api/"):
        session["auth_last_activity_at"] = now

csrf = CSRFProtect(app)

@app.get("/form-security-token")
def form_security_token():
    response=jsonify(csrf_token=generate_csrf())
    response.headers["Cache-Control"]="no-store, private"
    return response

@app.errorhandler(CSRFError)
def form_csrf_error(error):
    message="Le jeton de sécurité du formulaire a expiré ou est invalide. Revenez au formulaire et réessayez."
    if request.is_json or request.headers.get("X-PUNA-Offline-Sync")=="1":
        return jsonify(error=message),400
    return render_template("form_error.html",title="Formulaire non transmis",message=message),400

@app.errorhandler(413)
def form_upload_too_large(error):
    message="Les fichiers joints sont trop volumineux. Réduisez leur taille et réessayez."
    if request.is_json or request.headers.get("X-PUNA-Offline-Sync")=="1":
        return jsonify(error=message),413
    return render_template("form_error.html",title="Fichiers trop volumineux",message=message),413
db = SQLAlchemy(app)


def _pdf_document(title, rows):
    def pdf_text(value):
        return escape(str(value or "—")).replace("’", "'").replace("‘", "'").replace("–", "-").replace("—", "-")
    buffer = BytesIO()
    styles = getSampleStyleSheet()
    story = [Paragraph(pdf_text("PARTI DE L’UNITÉ NATIONALE"), styles["Title"]),
             Paragraph(pdf_text(title), styles["Heading2"]), Spacer(1, 18)]
    safe_rows = [[Paragraph(pdf_text(k), styles["BodyText"]),
                  Paragraph(pdf_text(v), styles["BodyText"])] for k, v in rows]
    table = Table(safe_rows, colWidths=[145, 350])
    table.setStyle(TableStyle([("BACKGROUND",(0,0),(0,-1),colors.HexColor("#eef2f7")),
        ("GRID",(0,0),(-1,-1),.4,colors.HexColor("#cbd5e1")),("VALIGN",(0,0),(-1,-1),"TOP"),
        ("PADDING",(0,0),(-1,-1),8)]))
    story.extend([table, Spacer(1, 18), Paragraph("Document généré automatiquement par PUNA DIGITAL.", styles["Italic"])])
    if title.startswith("REÇU "):
        from reportlab.platypus import Image as PdfImage
        doc = _document_settings()
        def mark(key, width):
            if not doc.get(key):
                return Spacer(width, 54)
            return PdfImage(BytesIO(base64.b64decode(doc[key].split(",")[1])), width, 54, kind="proportional")
        story.extend([Spacer(1,14), Table([[mark("stamp",60),
            [Paragraph(pdf_text(doc["sg_name"]), styles["Heading4"]),
             Paragraph(pdf_text(doc["sg_title"]), styles["Italic"]), mark("signature",150)]]],
            colWidths=[80,325])])
    SimpleDocTemplate(buffer, pagesize=A4).build(story)
    return buffer.getvalue()


def _send_member_email(recipient, subject, message, attachment_name, attachment_bytes):
    """Envoie les e-mails PUNA via l'API transactionnelle Brevo (sans SMTP)."""
    import base64
    import json
    from urllib.request import Request, urlopen
    from urllib.error import HTTPError, URLError

    recipient = (recipient or "").strip()
    if not recipient or not re.fullmatch(r"[^\s@]+@[^\s@]+\.[^\s@]+", recipient):
        app.logger.warning("E-mail membre non envoyé: adresse absente ou invalide.")
        return False

    api_key = os.environ.get("BREVO_API_KEY", "").strip()
    sender_email = os.environ.get("BREVO_SENDER_EMAIL", "").strip()
    sender_name = os.environ.get("BREVO_SENDER_NAME", "PUNA DIGITAL").strip() or "PUNA DIGITAL"
    reply_to = os.environ.get("BREVO_REPLY_TO", "").strip()
    if not api_key or not sender_email:
        app.logger.error("E-mail non envoyé: BREVO_API_KEY ou BREVO_SENDER_EMAIL manquant dans Railway.")
        return False

    plain_message = str(message or "")
    html_message = "<html><body><div style='font-family:Arial,sans-serif;white-space:pre-wrap;line-height:1.6'>" + html.escape(plain_message) + "</div></body></html>"
    payload = {
        "sender": {"name": sender_name, "email": sender_email},
        "to": [{"email": recipient}],
        "subject": str(subject or "PUNA DIGITAL")[:200],
        "textContent": plain_message,
        "htmlContent": html_message,
        "tags": ["puna-digital"],
    }
    if reply_to and re.fullmatch(r"[^\s@]+@[^\s@]+\.[^\s@]+", reply_to):
        payload["replyTo"] = {"email": reply_to, "name": sender_name}
    if attachment_bytes is not None and attachment_name:
        payload["attachment"] = [{
            "name": attachment_name,
            "content": base64.b64encode(attachment_bytes).decode("ascii"),
        }]

    try:
        request_data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        req = Request(
            "https://api.brevo.com/v3/smtp/email",
            data=request_data,
            headers={"accept": "application/json", "api-key": api_key, "content-type": "application/json"},
            method="POST",
        )
        with urlopen(req, timeout=25) as response:
            result = json.loads(response.read().decode("utf-8") or "{}")
            app.logger.info("E-mail Brevo accepté; destinataire=%s; message_id=%s", recipient, result.get("messageId"))
            return response.status in (200, 201, 202)
    except HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")[:1000]
        app.logger.error("Brevo a refusé l'e-mail (HTTP %s): %s", exc.code, detail)
        return False
    except (URLError, TimeoutError, OSError, ValueError) as exc:
        app.logger.exception("Erreur de communication avec l'API Brevo: %s", exc)
        return False
    except Exception:
        app.logger.exception("Échec inattendu de l'envoi via l'API Brevo.")
        return False


def _send_membership_document(member, title, subject, filename):
    pdf = _pdf_document(title, [
        ("Référence", member.reference), ("Catégorie", {"fondateur":"Membre fondateur","honneur":"Membre d’honneur","effectif":"Membre effectif","sympathisant":"Membre sympathisant"}.get(member.category, member.category)), ("Nationalité", getattr(member,"nationality",None) or "—"), ("Numéro membre", member.member_number or "En attente"),
        ("Nom complet", f"{member.last_name} {member.post_nom or ''} {member.first_name}"),
        ("E-mail", member.email), ("Téléphone", member.phone),
        ("Pays de résidence", getattr(member,"residence_country",None) or "République démocratique du Congo"),
        ("Région / province de résidence", getattr(member,"residence_region",None) or member.province),
        ("Ville de résidence", getattr(member,"residence_city",None) or member.city),
        ("Province actuelle / résidence", member.province),
        ("District / territoire actuel", member.current_district or member.current_territory or member.territory or member.city),
        ("Commune actuelle", member.current_commune or "—"), ("Quartier / localité actuelle", member.current_locality or "—"),
        ("Province d’origine", member.origin_province or "Non renseignée"),
        ("District / territoire d’origine", member.origin_district or member.origin_territory or "—"),
        ("Commune / secteur d’origine", member.origin_commune or "—"), ("Localité d’origine", member.origin_locality or "—"),
        ("Fédération", member.federation),
        ("Statut", {"pending":"Demande reçue - en examen","approved":"Adhésion validée","rejected":"Demande rejetée"}.get(member.status,member.status)),
        ("Date", datetime.now(timezone.utc).strftime("%d/%m/%Y %H:%M UTC"))])
    return _send_member_email(member.email, subject,
        f"Bonjour {member.first_name},\nVeuillez trouver en pièce jointe votre document PUNA DIGITAL. Référence : {member.reference}.",
        filename, pdf)



def _brevo_json_request(path, payload):
    """Appel JSON authentifié à l'API Brevo; ne journalise jamais la clé."""
    from urllib.request import Request, urlopen
    from urllib.error import HTTPError, URLError
    api_key = os.environ.get("BREVO_API_KEY", "").strip()
    if not api_key:
        return False, "BREVO_API_KEY manquante"
    try:
        req = Request("https://api.brevo.com/v3/" + path.lstrip("/"),
            data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
            headers={"accept":"application/json","api-key":api_key,"content-type":"application/json"},
            method="POST")
        with urlopen(req, timeout=25) as response:
            raw = response.read().decode("utf-8", errors="replace")
            return response.status in (200,201,202), raw[:500]
    except HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")[:500]
        app.logger.error("Brevo %s refusé (HTTP %s): %s", path, exc.code, detail)
        return False, "Brevo HTTP " + str(exc.code) + ": " + detail
    except (URLError, TimeoutError, OSError, ValueError) as exc:
        app.logger.exception("Erreur Brevo %s: %s", path, exc)
        return False, str(exc)[:300]


def _brevo_phone_number(phone):
    """Normalise un numéro congolais en format international sans + ni espaces."""
    digits = re.sub(r"\D", "", str(phone or ""))
    if digits.startswith("0"):
        digits = "243" + digits[1:]
    if not (6 <= len(digits) <= 15):
        return ""
    return digits


def _send_member_sms(phone, message):
    """SMS transactionnel Brevo. Nécessite un expéditeur SMS validé."""
    sender = os.environ.get("BREVO_SMS_SENDER", "").strip()
    recipient = _brevo_phone_number(phone)
    if not sender or not recipient:
        return False, "Expéditeur SMS ou téléphone international valide non configuré"
    return _brevo_json_request("transactionalSMS/send", {
        "sender": sender, "recipient": recipient, "content": str(message)[:1500],
        "type": "transactional", "unicodeEnabled": True, "tag": "puna-digital"
    })


def _send_member_whatsapp(phone, template_params):
    """WhatsApp transactionnel Brevo via un modèle approuvé Meta/Brevo."""
    sender = os.environ.get("BREVO_WHATSAPP_SENDER_NUMBER", "").strip()
    template_id = os.environ.get("BREVO_WHATSAPP_TEMPLATE_ID", "").strip()
    recipient = _brevo_phone_number(phone)
    if not sender or not template_id or not recipient:
        return False, "Numéro expéditeur, téléphone valide ou modèle WhatsApp approuvé non configuré"
    try:
        template_id = int(template_id)
    except ValueError:
        return False, "BREVO_WHATSAPP_TEMPLATE_ID doit être un identifiant numérique"
    return _brevo_json_request("whatsapp/sendMessage", {
        "senderNumber": sender, "contactNumbers": [recipient],
        "templateId": template_id, "params": template_params
    })


def _send_member_multichannel(member, subject, message, channels=None, attachment_name=None, attachment_bytes=None):
    """Envoie sur les canaux demandés et conserve un résultat indépendant par canal."""
    channels = set(channels or ("email", "sms", "whatsapp"))
    results = {}
    if "email" in channels:
        results["email"] = _send_member_email(member.email, subject, message, attachment_name, attachment_bytes)
    if "sms" in channels:
        ok, detail = _send_member_sms(member.phone, message)
        results["sms"] = ok
        if not ok:
            app.logger.warning("SMS membre %s non envoyé: %s", member.reference, detail)
    if "whatsapp" in channels:
        # Le modèle WhatsApp doit être créé et approuvé dans Brevo avec ces paramètres.
        params = {"subject": subject[:120], "message": message[:900]}
        ok, detail = _send_member_whatsapp(member.phone, params)
        results["whatsapp"] = ok
        if not ok:
            app.logger.warning("WhatsApp membre %s non envoyé: %s", member.reference, detail)
    for channel, ok in results.items():
        db.session.add(NotificationDelivery(member_reference=member.reference, channel=channel,
            status="accepted" if ok else "failed",
            error_message=None if ok else "Échec ou canal non configuré"))
    db.session.commit()
    return results

def _member_password_reset_serializer():
    return URLSafeTimedSerializer(app.config["SECRET_KEY"], salt="puna-member-password-reset-v1")


def _member_password_reset_token(account):
    credential = hashlib.sha256((account.password_hash or "").encode("utf-8")).hexdigest()
    return _member_password_reset_serializer().dumps({"id": account.id, "credential": credential})


def _member_password_reset_account(token, max_age=1800):
    try:
        payload = _member_password_reset_serializer().loads(token, max_age=max_age)
    except (BadSignature, SignatureExpired):
        return None
    if not isinstance(payload, dict) or not payload.get("id") or not payload.get("credential"):
        return None
    account = db.session.get(MemberAccount, payload["id"])
    if not account or not account.active:
        return None
    member = MembershipApplication.query.filter_by(reference=account.member_reference, status="approved").first()
    if not member:
        return None
    current = hashlib.sha256((account.password_hash or "").encode("utf-8")).hexdigest()
    if not secrets.compare_digest(str(payload["credential"]), current):
        return None
    return account


def _send_member_welcome_email(member, account, temporary_password=None):
    """Envoie le message de bienvenue avec un lien d'activation individuel."""
    pdf = _pdf_document("FICHE DE VALIDATION D’ADHÉSION ET ATTRIBUTION DE CARTE", [
        ("Référence", member.reference),
        ("Numéro de membre", member.member_number or "En attente"),
        ("Nom complet", f"{member.last_name} {member.post_nom or ''} {member.first_name}"),
        ("Catégorie", {"fondateur":"Membre fondateur","honneur":"Membre d’honneur","effectif":"Membre effectif","sympathisant":"Membre sympathisant"}.get(member.category, member.category)),
        ("Statut", "ADHÉSION VALIDÉE"),
        ("Date de validation", (member.reviewed_at or datetime.now(timezone.utc)).strftime("%d/%m/%Y %H:%M UTC")),
    ])
    login_url = url_for("member_login", _external=True)
    reset_url = url_for("member_reset_password", token=_member_password_reset_token(account), _external=True)
    full_name = " ".join(part for part in (member.last_name, member.post_nom, member.first_name) if part)
    languages = [lang for lang in (member.notification_languages or "fr").split(",") if lang in SUPPORTED_LANGUAGES][:2] or ["fr"]
    access = (
        f"Votre adresse e-mail de connexion : {member.email}\n"
        "Pour activer votre accès ou choisir un nouveau mot de passe, ouvrez ce lien sécurisé :\n"
        f"{reset_url}\n"
        "Ce lien est personnel, valable 30 minutes et utilisable une seule fois."
    )
    message = (
        f"Bonjour {full_name},\n\n"
        "Félicitations ! Votre demande d’adhésion au Parti de l’Unité Nationale (PUNA) a été approuvée. "
        "Bienvenue au sein du parti.\n\n"
        f"Votre numéro officiel de membre est : {member.member_number}.\n"
        f"{access}\n"
        f"Accédez à votre espace membre : {login_url}\n\n"
        "Votre fiche de validation est jointe à ce message. "
        "Conservez-la avec votre numéro de membre. Ne communiquez jamais votre mot de passe à un tiers.\n\n"
        "Le Secrétariat national\nPARTI DE L’UNITÉ NATIONALE"
    )
    messages = {
        "fr": message,
        "en": (
            f"Hello {full_name},\n\nYour membership application has been approved.\n"
            f"Member number: {member.member_number}.\nLogin email: {member.email}\n"
            f"Set your password using this personal, single-use link (valid for 30 minutes):\n{reset_url}\n"
            f"Member portal: {login_url}\n\nYour approval document is attached. Never share your password.\n"
            "National Secretariat — PUNA DIGITAL"
        ),
        "ln": (
            f"Mbote {full_name},\n\nBosengi na yo ya kozala membre endimami.\n"
            f"Nimero ya membre: {member.member_number}.\nEmail ya kokota: {member.email}\n"
            f"Tia mot de passe na yo na nzela oyo ya sekele (miniti 30, mbala moko):\n{reset_url}\n"
            f"Esika ya membre: {login_url}\n\nMokanda ya kondimama ezali na email oyo. Kopesa moto mosusu mot de passe na yo te.\n"
            "Secrétariat national — PUNA DIGITAL"
        ),
    }
    subjects = {"fr": "Adhésion validée", "en": "Membership approved", "ln": "Bosengi ya kozala membre endimami"}
    message = "\n\n--------------------\n\n".join(messages[lang] for lang in languages)
    subject = "PUNA DIGITAL - " + " / ".join(subjects[lang] for lang in languages)
    # Le lien de création du mot de passe est transmis uniquement par e-mail.
    email_result = _send_member_multichannel(
        member, subject, message, channels=("email",),
        attachment_name=f"Validation-adhesion-{member.member_number}.pdf",
        attachment_bytes=pdf,
    )
    generic_notice = (
        f"Bonjour {member.first_name}, votre adhésion PUNA est validée. "
        f"Votre numéro de membre est {member.member_number}. Consultez votre adresse e-mail "
        "pour activer votre espace membre. PUNA DIGITAL."
    )
    notices = {"fr": generic_notice, "en": "Your PUNA membership application was approved. Check your email to activate your account.", "ln": "Bosengi na yo ya kozala membre ya PUNA endimami. Tala email na yo mpo na kofungola compte."}
    generic_notice = "\n".join(notices[lang] for lang in languages)
    other_results = _send_member_multichannel(
        member, subject, generic_notice, channels=("sms", "whatsapp"),
    )
    return any(email_result.values()) or any(other_results.values())


def _send_contribution_receipt(contribution, member):
    pdf = _pdf_document("REÇU DE COTISATION - PAIEMENT CONFIRMÉ", [
        ("Référence reçu", contribution.reference), ("Référence membre", member.reference),
        ("Membre", f"{member.last_name} {member.first_name}"),
        ("Montant payé", f"{contribution.amount} {contribution.currency}"),
        ("Canal", contribution.method), ("Transaction", contribution.provider_transaction or "Validation administrative"),
        ("Statut", "PAIEMENT CONFIRMÉ"), ("Date", datetime.now(timezone.utc).strftime("%d/%m/%Y %H:%M UTC"))])
    return _send_member_email(member.email, "PUNA DIGITAL - Reçu de cotisation confirmé",
        f"Bonjour {member.first_name},\nVotre cotisation a été confirmée. Votre reçu est joint. Référence : {contribution.reference}.",
        f"Recu-{contribution.reference}.pdf", pdf)


def _send_finance_entry_receipt(entry, member):
    """Envoie le reçu PDF de toute recette locale liée à un membre validé."""
    pdf = _pdf_document("REÇU OFFICIEL - PAIEMENT CONFIRMÉ", [
        ("Référence reçu", entry.reference or f"FIN-{entry.id}"),
        ("Référence membre", member.reference),
        ("Numéro de membre", member.member_number or "—"),
        ("Membre", f"{member.last_name} {member.post_nom or ''} {member.first_name}".strip()),
        ("Nature du paiement", entry.category),
        ("Description", entry.description),
        ("Montant payé", f"{entry.amount} {entry.currency}"),
        ("Mode de paiement", entry.payment_method or "—"),
        ("Référence de transaction", entry.reference or "Validation administrative"),
        ("Statut", "PAIEMENT CONFIRMÉ"),
        ("Date", (entry.occurred_at or datetime.now(timezone.utc)).strftime("%d/%m/%Y %H:%M UTC")),
    ])
    reference = entry.reference or f"FIN-{entry.id}"
    return _send_member_email(
        member.email, "PUNA DIGITAL - Reçu de paiement confirmé",
        f"Bonjour {member.first_name},\nVotre paiement ({entry.category}) a été enregistré et confirmé. "
        f"Votre reçu officiel est joint. Référence : {reference}.",
        f"Recu-{reference}.pdf", pdf)

SUPPORTED_LANGUAGES = ("fr", "en", "ln")
LANGUAGE_LABELS = {"fr": "Français", "en": "English", "ln": "Lingála"}
UI_TRANSLATIONS = {
    "en": {
        "ESPACE DE GESTION":"MANAGEMENT AREA","Menu":"Menu","Tableau de bord":"Dashboard",
        "ORGANISATION":"ORGANIZATION","Structures":"Structures","Membres":"Members",
        "Responsables":"Officials","Paramètres des représentants":"Representatives settings",
        "ACTIVITÉS & RESSOURCES":"ACTIVITIES & RESOURCES","Activités":"Activities",
        "Actualités":"News","Documents":"Documents","FINANCES":"FINANCE",
        "Finances":"Finance","Cotisations":"Membership dues","Tarification":"Pricing",
        "SYSTÈME":"SYSTEM","Administration":"Administration","Identité visuelle":"Visual identity",
        "Carrousel d’accueil":"Home carousel","Journal d’audit":"Audit log",
        "Campagnes e-mail":"Email campaigns","Mon profil":"My profile",
        "Mon mot de passe":"My password","Déconnexion":"Log out","En ligne":"Online",
        "Espace numérique":"Digital platform","Accueil":"Home","Adhésion":"Membership",
        "Suivi":"Tracking","Suivre ma demande":"Track my application","Cotisation":"Contribution",
        "Contact":"Contact","Le parti":"The party","Vision & identité":"Vision & identity",
        "Retrouvez le PUNA":"Connect with PUNA","Tous droits réservés.":"All rights reserved.",
        "Veuillez patienter…":"Please wait…","Langue":"Language","Choisir la langue":"Choose language",
        "Espace public":"Public area","Espace membre":"Member area","Connexion":"Sign in",
        "Paramètres":"Settings","Rechercher":"Search","Ajouter":"Add","Modifier":"Edit",
        "Supprimer":"Delete","Enregistrer":"Save","Annuler":"Cancel","Fermer":"Close",
        "Valider":"Approve","Exporter":"Export","Imprimer":"Print","Aucun résultat":"No results",
        "Nom":"Last name","Prénom":"First name","Téléphone":"Phone","Province":"Province",
        "Statut":"Status","Date":"Date","Actions":"Actions","Montant":"Amount",
    },
    "ln": {
        "ESPACE DE GESTION":"ESIKA YA BOYANGELI","Tableau de bord":"Etando ya bokambi",
        "ORGANISATION":"EBONGISELI","Structures":"Biteni ya ebongiseli","Membres":"Bandimi",
        "Responsables":"Bakambi","ACTIVITÉS & RESSOURCES":"MISALA MPE BILOKO",
        "Activités":"Misala","Actualités":"Nsango","Documents":"Mikanda",
        "FINANCES":"MBONGO","Finances":"Boyangeli ya mbongo","Cotisations":"Makabo ya bandimi",
        "SYSTÈME":"SISTEME","Administration":"Boyangeli","Mon profil":"Profil na ngai",
        "Mon mot de passe":"Mot de sekele na ngai","Déconnexion":"Kobima",
        "En ligne":"Na internet","Espace numérique":"Etando ya nimero",
        "Accueil":"Ndako","Adhésion":"Kokota na parti","Suivi":"Kolandela",
        "Suivre ma demande":"Landela bosengi na ngai","Cotisation":"Likabo",
        "Contact":"Kosolola","Le parti":"Parti","Documents":"Mikanda",
        "Retrouvez le PUNA":"Bokutana na PUNA","Langue":"Lokota",
        "Choisir la langue":"Pona lokota","Espace public":"Etando ya bato nyonso",
        "Espace membre":"Etando ya mondimi","Connexion":"Kokota",
        "Paramètres":"Bobongisi","Rechercher":"Koluka","Ajouter":"Kobakisa",
        "Modifier":"Kobongola","Supprimer":"Kolongola","Enregistrer":"Kobomba",
        "Annuler":"Kolongola","Fermer":"Kokanga","Valider":" Kondimisa",
        "Exporter":"Kobimisa","Imprimer":"Konyata","Aucun résultat":"Eyano ezali te",
        "Nom":"Kombo ya libota","Prénom":"Kombo","Téléphone":"Telefone",
        "Province":"Etuka","Statut":"Ezalela","Date":"Mokolo","Actions":"Misala",
        "Montant":"Motango",
    },
}


UI_TRANSLATIONS["en"].update({
"Un environnement numérique dédié aux personnes dûment habilitées pour administrer les activités et les ressources de la plateforme.":"A digital environment for duly authorized people to administer platform activities and resources.",
"L’accès administrateur n’est pas configuré. Définissez ADMIN_USERNAME et ADMIN_PASSWORD_HASH dans les variables secrètes du serveur.":"Administrator access is not configured. Set ADMIN_USERNAME and ADMIN_PASSWORD_HASH in the server's secret variables.",
"Consultez l’état de votre dossier à l’aide de votre référence et du numéro de téléphone utilisés lors de l’inscription.":"Check your application status using your reference and the phone number used during registration.",
"Votre demande a été enregistrée sous la référence ci-dessous. La confirmation de paiement n’est acquise qu’après vérification officielle.":"Your request has been recorded under the reference below. Payment is confirmed only after official verification.",
"Protégez votre compte et gardez votre mot de passe confidentiel.":"Protect your account and keep your password confidential.",
"Bienvenue dans votre espace membre PUNA.":"Welcome to your PUNA member area.",
"SECRÉTARIAT GÉNÉRAL · DEMANDE ENREGISTRÉE":"GENERAL SECRETARIAT · APPLICATION RECORDED",
"DEMANDE ENREGISTRÉE · SECRÉTARIAT FINANCIER":"REQUEST RECORDED · FINANCE SECRETARIAT",
"Votre demande est enregistrée.":"Your request has been recorded."
});
UI_TRANSLATIONS["en"].update({
"PLATEFORME INSTITUTIONNELLE":"INSTITUTIONAL PLATFORM","INFORMATION · ORGANISATION · TRANSPARENCE":"INFORMATION · ORGANIZATION · TRANSPARENCY",
"QUI SOMMES-NOUS ?":"WHO ARE WE?","Le Parti de":"The Party of","l’Unité Nationale":"National Unity",
"Le PUNA est un parti politique de la République démocratique du Congo. Cet espace numérique a vocation à présenter son identité institutionnelle, ses textes de référence, son organisation et ses activités.":"PUNA is a political party in the Democratic Republic of the Congo. This digital space presents its institutional identity, reference documents, organization and activities.",
"Les informations historiques, les orientations officielles et les responsabilités seront publiées après vérification et validation des documents du parti.":"Historical information, official positions and responsibilities will be published after verification and validation of party documents.",
"Consulter les espaces d’information":"Explore information sections","RESPONSABILITÉS & REPRÉSENTATION":"RESPONSIBILITIES & REPRESENTATION","Les représentants du PUNA":"PUNA representatives",
"À LA UNE · REVUE DE PRESSE":"FEATURED · PRESS REVIEW","Le PUNA en mouvement":"PUNA in action","VIDÉOS & RÉSEAUX SOCIAUX":"VIDEOS & SOCIAL MEDIA","Le PUNA en images":"PUNA in pictures",
"RESSOURCES INSTITUTIONNELLES":"INSTITUTIONAL RESOURCES","Comprendre le PUNA":"Understanding PUNA","Statuts du parti":"Party statutes","Règlement intérieur":"Internal regulations","Programme politique":"Political program",
"Publication à venir":"To be published","Consulter le document":"View document","Actualités & communiqués":"News & announcements","Accueil":"Home","Suivi":"Tracking","Cotisations":"Contributions","Documents":"Documents","Actualités":"News",
"Imprimer · A4":"Print · A4","Imprimer · Thermique 80 mm":"Print · 80 mm thermal","COPIE SERVICE FINANCIER":"FINANCE DEPARTMENT COPY","COPIE DU MEMBRE":"MEMBER COPY","REÇU DE COTISATION":"CONTRIBUTION RECEIPT",
"Document justificatif d’un encaissement confirmé":"Proof of confirmed payment","Référence du reçu":"Receipt reference","Date d’émission":"Issue date","Numéro du membre":"Member number","MONTANT REÇU":"AMOUNT RECEIVED",
"Signature du caissier":"Cashier signature","Signature du membre":"Member signature","Document généré par PUNA DIGITAL.":"Document generated by PUNA DIGITAL.","Conservez ce reçu.":"Please keep this receipt.",
"PAIEMENT CONFIRMÉ":"PAYMENT CONFIRMED","Reçu N°":"Receipt No.","Date":"Date","Membre":"Member","N° membre":"Member No.","Province":"Province","Mode":"Method","Réf. paiement":"Payment ref.",
"Merci pour votre engagement au sein du PUNA.":"Thank you for your commitment to PUNA.",
"ESPACE PERSONNEL":"PERSONAL AREA","CONNEXION MEMBRE":"MEMBER SIGN-IN","Votre engagement,":"Your commitment,","votre espace.":"your space.",
"Bienvenue":"Welcome","Identifiant membre":"Member username","Votre mot de passe":"Your password","Accéder à mon espace":"Access my account",
"Retour au site institutionnel":"Back to institutional website","Retrouvez le PUNA":"Connect with PUNA","Tous droits réservés.":"All rights reserved.",
"Centre de pilotage":"Control center","Vue synthétique des activités et des données institutionnelles.":"Overview of activities and institutional data.",
"ÉVOLUTION DES ADHÉSIONS":"MEMBERSHIP TRENDS","Demandes reçues":"Applications received","Détails":"Details","RÉPARTITION":"BREAKDOWN","Statut des dossiers":"Application status",
"SUIVI FINANCIER":"FINANCIAL MONITORING","Recettes et dépenses":"Income and expenses","Voir les finances":"View finances","AGENDA":"SCHEDULE","Prochaines activités":"Upcoming activities","Tout voir":"View all",
"Aucune activité planifiée.":"No activities scheduled.","COMMUNICATION":"COMMUNICATION","Publications récentes":"Recent publications","Aucune publication enregistrée.":"No publications recorded.",
"Référence institutionnelle":"Institutional reference","Mon profil":"My profile","Gérez vos informations personnelles et votre photo de compte.":"Manage your personal information and account photo.",
"Nom complet":"Full name","Identifiant":"Username","Adresse e-mail":"Email address","Téléphone":"Phone","Importer une photo":"Upload a photo","Enregistrer les modifications":"Save changes","Annuler":"Cancel","Déconnexion":"Log out","Administration":"Administration"
});
UI_TRANSLATIONS["ln"].update({
"PLATEFORME INSTITUTIONNELLE":"ETANDO YA EBONGISELI","QUI SOMMES-NOUS ?":"TOZALI BANANI?","Le Parti de":"Parti ya","l’Unité Nationale":"Bomoko ya Ekolo",
"RESPONSABILITÉS & REPRÉSENTATION":"MIKUMBA MPE BAKAMBI","Les représentants du PUNA":"Bamonisi ya PUNA","À LA UNE · REVUE DE PRESSE":"NSANGO YA NTINA · BANSANGO","Le PUNA en mouvement":"PUNA na misala",
"VIDÉOS & RÉSEAUX SOCIAUX":"BAVIDEO MPE BA REZO SOSIALE","Le PUNA en images":"PUNA na bililingi","RESSOURCES INSTITUTIONNELLES":"MIKANDA YA EBONGISELI","Comprendre le PUNA":"Koyeba PUNA",
"Statuts du parti":"Mibeko ya parti","Règlement intérieur":"Mibeko ya kati","Programme politique":"Programɛ ya politiki","Publication à venir":"Ekobima kala mingi te","Consulter le document":"Kotala mokanda",
"Actualités & communiqués":"Bansango mpe mayebisi","Accueil":"Ndako","Suivi":"Kolandela","Cotisations":"Makabo","Documents":"Mikanda","Actualités":"Bansango",
"Imprimer · A4":"Konyata · A4","Imprimer · Thermique 80 mm":"Konyata · Thermique 80 mm","REÇU DE COTISATION":"MOKANDA YA LIKABO","Document justificatif d’un encaissement confirmé":"Mokanda ya kondimisa lifuti",
"Référence du reçu":"Nimero ya mokanda","Date d’émission":"Mokolo ya kobimisa","Numéro du membre":"Nimero ya mondimi","MONTANT REÇU":"MOTANGO OYO EZWAMI",
"Signature du caissier":"Sinya ya mobombi mbongo","Signature du membre":"Sinya ya mondimi","PAIEMENT CONFIRMÉ":"LIFUTI ENDIMAMI","Reçu N°":"Mokanda No.","Date":"Mokolo","Membre":"Mondimi","N° membre":"Nimero ya mondimi","Province":"Etuka","Mode":"Lolenge","Réf. paiement":"Nimero ya lifuti",
"Merci pour votre engagement au sein du PUNA.":"Matondi mpo na komipesa na yo na PUNA.","Conservez ce reçu.":"Bomba mokanda oyo.",
"ESPACE PERSONNEL":"ESIKA NA NGAI","CONNEXION MEMBRE":"KOKOTA YA MONDIMI","Votre engagement,":"Komipesa na yo,","votre espace.":"esika na yo.",
"Bienvenue":"Boyei malamu","Identifiant membre":"Nkombo ya kokota ya mondimi","Votre mot de passe":"Mot de sekele na yo","Accéder à mon espace":"Kokota na esika na ngai",
"Retour au site institutionnel":"Kozonga na site ya PUNA","Retrouvez le PUNA":"Bokutana na PUNA","Centre de pilotage":"Esika ya bokambi","Demandes reçues":"Masengi oyo ezwami","Détails":"Makambo mosusu",
"Prochaines activités":"Misala ekoya","Aucune activité planifiée.":"Mosala moko te ebongisami.","Publications récentes":"Mikanda ya sika","Aucune publication enregistrée.":"Mokanda moko te ekomami.",
"Référence institutionnelle":"Mokanda ya ebongiseli","Mon profil":"Profil na ngai","Nom complet":"Kombo mobimba","Identifiant":"Nkombo ya kokota","Adresse e-mail":"Adrɛsi ya email","Téléphone":"Telefone",
"Importer une photo":"Kotia foto","Enregistrer les modifications":"Kobomba mbongwana","Annuler":"Kolongola","Déconnexion":"Kobima","Administration":"Boyangeli"
});


UI_TRANSLATIONS["en"].update({
"ACCÈS ADMINISTRATEUR":"ADMINISTRATOR ACCESS","La gestion du PUNA,":"PUNA management,","en toute confiance.":"with confidence.",
"Un environnement numérique dédié aux personnes dûment habilitées pour administrer les activités et les ressources de la plateforme.":"A digital environment for duly authorized people to manage platform activities and resources.",
"Configuration requise":"Configuration required","L’accès administrateur n’est pas configuré. Définissez ADMIN_USERNAME et ADMIN_PASSWORD_HASH dans les variables secrètes du serveur.":"Administrator access is not configured. Set ADMIN_USERNAME and ADMIN_PASSWORD_HASH in the server's secret variables.",
"Identifiant administrateur":"Administrator username","Votre identifiant":"Your username","Afficher":"Show","Connexion privée. Les accès sont réservés aux administrateurs autorisés.":"Private sign-in. Access is restricted to authorized administrators.",
"SECRÉTARIAT GÉNÉRAL · DEMANDE ENREGISTRÉE":"GENERAL SECRETARIAT · APPLICATION RECORDED","Votre fiche a bien été transmise.":"Your application has been submitted.",
"Votre demande d’adhésion électronique, avec photo et signature, a été enregistrée. Elle reste soumise à l’examen et au visa des services compétents du PUNA. Cette confirmation ne constitue pas une admission définitive.":"Your electronic membership application, including photo and signature, has been recorded. It remains subject to review and approval by the competent PUNA services. This confirmation does not constitute final admission.",
"Référence de suivi :":"Tracking reference:","Conservez cette référence pour tout échange avec le secrétariat.":"Keep this reference for any communication with the secretariat.",
"DEMANDE ENREGISTRÉE · SECRÉTARIAT FINANCIER":"REQUEST RECORDED · FINANCE SECRETARIAT","Votre demande est enregistrée.":"Your request has been recorded.",
"Votre demande a été enregistrée sous la référence ci-dessous. La confirmation de paiement n’est acquise qu’après vérification officielle.":"Your request has been recorded under the reference below. Payment is confirmed only after official verification.",
"Référence de paiement :":"Payment reference:","Passerelle de paiement disponible":"Payment gateway available",
"Vous allez quitter le site PUNA pour autoriser la transaction auprès du prestataire. PUNA ne collecte ni ne stocke le PIN Mobile Money, le numéro de carte ou le CVV.":"You will leave the PUNA website to authorize the transaction with the provider. PUNA does not collect or store Mobile Money PINs, card numbers or CVVs.",
"Choisissez le réseau de votre carte bancaire":"Choose your bank card network","Continuer vers le paiement sécurisé":"Continue to secure payment",
"Votre demande est en attente de vérification manuelle. Le service financier communiquera les coordonnées bancaires officielles et validera le paiement après contrôle du justificatif.":"Your request is awaiting manual verification. The finance department will provide official bank details and validate payment after checking the proof.",
"La passerelle automatique n’est pas configurée sur ce serveur. Aucun débit n’a été effectué. Contactez le service financier pour les modalités officielles.":"The automatic gateway is not configured on this server. No debit has been made. Contact the finance department for official payment instructions.",
"Suivre ma demande d’adhésion":"Track my membership application","Consultez l’état de votre dossier à l’aide de votre référence et du numéro de téléphone utilisés lors de l’inscription.":"Check your application status using your reference and the phone number used during registration.",
"Référence de demande":"Application reference","Numéro de téléphone utilisé":"Phone number used","Vérifier mon dossier":"Check my application",
"RÉSULTAT DE LA CONSULTATION":"QUERY RESULT","Adhésion validée":"Membership approved","Votre numéro de membre est :":"Your member number is:","Conservez ce numéro pour vos démarches et cotisations.":"Keep this number for your procedures and contributions.",
"Demande non approuvée":"Application not approved","Demande reçue – en attente d’examen":"Application received – pending review",
"Votre dossier a été enregistré. La soumission ne vaut pas admission automatique.":"Your application has been recorded. Submission does not mean automatic admission.",
"ESPACE PERSONNEL SÉCURISÉ":"SECURE PERSONAL AREA","Bienvenue dans votre espace membre PUNA.":"Welcome to your PUNA member area.",
"Mon compte":"My account","Mon statut":"My status","Membre validé":"Approved member","Sécurité":"Security",
"Protégez votre compte et gardez votre mot de passe confidentiel.":"Protect your account and keep your password confidential.",
"Changer mon mot de passe":"Change my password","Adhésion validée":"Membership approved",
"Organisation territoriale du parti":"Territorial organization of the party","Les organes provinciaux sont administrés par les Comités Exécutifs Provinciaux.":"Provincial bodies are administered by Provincial Executive Committees.",
"Ajouter une structure":"Add an organizational unit","Nom de la structure":"Unit name","Organe statutaire":"Statutory body","Choisir":"Choose",
"Organe national":"National body","Comité Exécutif Provincial":"Provincial Executive Committee","Comité Urbain":"Urban Committee",
"Comité Communal ou Territorial":"Communal or Territorial Committee","Comité des Secteurs / Cités / Quartiers urbains":"Sectors / Cities / Urban Neighborhoods Committee",
"Comité des Groupements / Quartiers / Localités":"Groupings / Neighborhoods / Localities Committee","Cellule urbaine ou localité rurale":"Urban cell or rural locality",
"Fédération (structure existante)":"Federation (existing structure)","Section (structure existante)":"Section (existing structure)",
"Sélectionner":"Select","Localisation":"Location","Rattachement hiérarchique":"Parent organizational unit","Aucun / niveau supérieur":"None / top level","Description":"Description",
"Enregistrer la structure":"Save organizational unit","Cette opération ajoute uniquement les comités provinciaux manquants et conserve les structures déjà enregistrées.":"This operation only adds missing provincial committees and preserves existing structures."
});
UI_TRANSLATIONS["ln"].update({
"ACCÈS ADMINISTRATEUR":"KOKOTA YA MOKAMBI","Bienvenue":"Boyei malamu","Identifiant administrateur":"Nkombo ya mokambi","Mot de passe":"Mot de sekele",
"Votre identifiant":"Nkombo na yo","Afficher":"Komonisa","Configuration requise":"Ebongiseli esengeli",
"Votre fiche a bien été transmise.":"Fiche na yo etindami malamu.","Référence de suivi :":"Nimero ya kolandela:",
"Conservez cette référence pour tout échange avec le secrétariat.":"Bomba nimero oyo mpo na kosolola na sekretaria.",
"Suivre ma demande d’adhésion":"Kolandela bosengi ya kokota na parti","Référence de demande":"Nimero ya bosengi","Numéro de téléphone utilisé":"Nimero ya telefone oyo osalelaki",
"Vérifier mon dossier":"Kotala dosie na ngai","RÉSULTAT DE LA CONSULTATION":"EYANO YA KOTALA","Adhésion validée":"Kokota na parti endimami",
"Votre numéro de membre est :":"Nimero ya mondimi na yo ezali:","Demande non approuvée":"Bosengi endimami te",
"Demande reçue – en attente d’examen":"Bosengi ezwami – ezali kozela botali",
"ESPACE PERSONNEL SÉCURISÉ":"ESIKA YA NGAI YA SEKELE","Bienvenue dans votre espace membre PUNA.":"Boyei malamu na esika ya bandimi ya PUNA.",
"Mon compte":"Compte na ngai","Mon statut":"Ezalela na ngai","Membre validé":"Mondimi endimami","Sécurité":"Bobateli",
"Changer mon mot de passe":"Kobongola mot de sekele na ngai","Organisation territoriale du parti":"Ebongiseli ya etuka ya parti",
"Ajouter une structure":"Kobakisa eteni ya ebongiseli","Nom de la structure":"Kombo ya eteni","Organe statutaire":"Organe ya mibeko",
"Localisation":"Esika","Description":"Ndimbola","Enregistrer la structure":"Kobomba eteni ya ebongiseli"
});


UI_TRANSLATIONS["en"].update({
"Le Parti":"The party",
"ESPACE VIDÉO OFFICIEL":"OFFICIAL VIDEO AREA",
"Ce compte administrateur est désactivé. Contactez le responsable technique.":"This administrator account is disabled. Contact technical support.",
"Aucun compte administrateur n’est configuré. Contactez le responsable technique.":"No administrator account is configured. Contact technical support.",
"Identifiants incorrects. Veuillez réessayer.":"Incorrect credentials. Please try again.",
"Le mot de passe actuel est incorrect.":"The current password is incorrect.",
"Le nouveau mot de passe doit contenir au moins 14 caractères.":"The new password must contain at least 14 characters.",
"La confirmation ne correspond pas.":"The confirmation does not match.",
"Choisissez un mot de passe différent de l'ancien.":"Choose a password different from the old one.",
"Votre nouveau mot de passe est enregistré. Vous pouvez continuer.":"Your new password has been saved. You may continue.",
"Cet identifiant est déjà utilisé par un autre compte.":"This username is already used by another account.",
"Votre profil a été mis à jour.":"Your profile has been updated.",
"Vous êtes déconnecté de l’espace de gestion.":"You have signed out of the management area.",
"Identifiant ou mot de passe incorrect, ou adhésion non validée.":"Incorrect username or password, or membership not approved.",
"Vous êtes déconnecté de votre espace membre.":"You have signed out of your member area.",
"Vos coordonnées personnelles ont été mises à jour.":"Your personal details have been updated.",
"Les autorisations personnelles du membre ont été mises à jour.":"The member's personal permissions have been updated.",
"Statut de publication mis à jour.":"Publication status updated.",
"Le titre et le contenu sont obligatoires.":"Title and content are required.",
"Publication mise à jour.":"Publication updated.",
"Publication enregistrée.":"Publication saved.",
"Cotisation confirmée et enregistrée en recettes.":"Contribution confirmed and recorded as income.",
"Demande de cotisation rejetée. Aucune recette n’a été comptabilisée.":"Contribution request rejected. No income was recorded.",
"Carrousel mis à jour.":"Carousel updated.",
"Les paramètres de l’identité visuelle ont été enregistrés.":"Visual identity settings saved.",
"La grille tarifaire a été enregistrée.":"Pricing table saved.",
"Le titre, l’objet et le message sont obligatoires.":"Title, subject and message are required.",
"Brouillon créé. Aucun e-mail n’a encore été envoyé.":"Draft created. No email has been sent yet.",
"L’API Brevo n’est pas configurée. Ajoutez BREVO_API_KEY et BREVO_SENDER_EMAIL dans les variables Railway avant l’envoi.":"SMTP is not configured. Add the SMTP variables in Railway before sending.",
"E-mail de test envoyé.":"Test email sent.",
"Confirmez explicitement l’envoi.":"Please explicitly confirm sending.",
"Décision enregistrée.":"Decision saved.",
"Structure enregistrée.":"Organizational unit saved.",
"Activité enregistrée.":"Activity saved.",
"Document ajouté au référentiel.":"Document added to the repository.",
"Écriture financière mise à jour.":"Financial entry updated.",
"Opération annulée et conservée dans l'historique. Les totaux ont été recalculés.":"Operation cancelled and retained in history. Totals have been recalculated.",
"Compte créé. Communiquez ses identifiants par un canal privé.":"Account created. Share its credentials through a private channel.",
"Statut du compte mis à jour.":"Account status updated.",
"Habilitation du compte mise à jour.":"Account authorization updated.",
"Modification enregistrée.":"Changes saved."
});
UI_TRANSLATIONS["ln"].update({
"Ce compte administrateur est désactivé. Contactez le responsable technique.":"Compte ya mokambi ekangami. Solola na moto ya tekiniki.",
"Aucun compte administrateur n’est configuré. Contactez le responsable technique.":"Compte ya mokambi ebongisami te. Solola na moto ya tekiniki.",
"Identifiants incorrects. Veuillez réessayer.":"Nkombo to mot de sekele ezali malamu te. Meká lisusu.",
"Le mot de passe actuel est incorrect.":"Mot de sekele ya sikoyo ezali malamu te.",
"Le nouveau mot de passe doit contenir au moins 14 caractères.":"Mot de sekele ya sika esengeli kozala na bilembo 14 to koleka.",
"La confirmation ne correspond pas.":"Bondimisi ekokani te.",
"Votre profil a été mis à jour.":"Profil na yo ebongisami.",
"Vous êtes déconnecté de l’espace de gestion.":"Obimi na esika ya boyangeli.",
"Identifiant ou mot de passe incorrect, ou adhésion non validée.":"Nkombo to mot de sekele ezali malamu te, to kokota na parti endimami naino te.",
"Vous êtes déconnecté de votre espace membre.":"Obimi na esika ya bandimi.",
"Vos coordonnées personnelles ont été mises à jour.":"Makambo na yo ebongisami.",
"Statut de publication mis à jour.":"Ezalela ya mokanda ebongisami.",
"Publication mise à jour.":"Mokanda ebongisami.",
"Publication enregistrée.":"Mokanda ebombami.",
"Cotisation confirmée et enregistrée en recettes.":"Likabo endimami mpe ekomami na mbongo oyo ekoti.",
"Carrousel mis à jour.":"Carrousel ebongisami.",
"La grille tarifaire a été enregistrée.":"Ntalo ebombami.",
"Brouillon créé. Aucun e-mail n’a encore été envoyé.":"Mokanda ya liboso esalemi. Email etindami naino te.",
"E-mail de test envoyé.":"Email ya komeka etindami.",
"Décision enregistrée.":"Ekateli ebombami.",
"Structure enregistrée.":"Eteni ya ebongiseli ebombami.",
"Activité enregistrée.":"Mosala ebombami.",
"Document ajouté au référentiel.":"Mokanda ebakisami na biloko ya PUNA.",
"Compte créé. Communiquez ses identifiants par un canal privé.":"Compte esalemi. Pesa makambo ya kokota na nzela ya sekele.",
"Statut du compte mis à jour.":"Ezalela ya compte ebongisami.",
"Modification enregistrée.":"Mbongwana ebombami."
});
def translated_flash_messages(*args, **kwargs):
    messages = _flask_get_flashed_messages(*args, **kwargs)
    if kwargs.get("with_categories", False):
        return [(category, translate_ui(message)) for category, message in messages]
    return [translate_ui(message) for message in messages]


UI_TRANSLATIONS["en"].update({
"COMMUNICATION INSTITUTIONNELLE":"INSTITUTIONAL COMMUNICATION","Campagnes e-mail":"Email campaigns",
"Préparez les communications destinées aux membres approuvés. Chaque campagne commence en brouillon : aucun message n’est envoyé avant votre confirmation.":"Prepare communications for approved members. Each campaign starts as a draft; no message is sent before your confirmation.",
"Créer une campagne":"Create a campaign","Titre interne":"Internal title","Objet du courriel":"Email subject","Province ciblée (facultatif)":"Target province (optional)",
"Tous les membres approuvés":"All approved members","Message":"Message","Enregistrer le brouillon":"Save draft","Historique des campagnes":"Campaign history","Aucune campagne enregistrée.":"No campaigns recorded.",
"CAMPAGNE E-MAIL":"EMAIL CAMPAIGN","Objet":"Subject","Retour aux campagnes":"Back to campaigns","Destinataires":"Recipients","Envoyés":"Sent","Échecs":"Failures","Restants":"Remaining",
"Contenu du message":"Message content","Envoyer un e-mail de test":"Send a test email","Adresse de test":"Test address","Envoyer le test":"Send test",
"Lancer la campagne":"Launch campaign","Confirmer et envoyer le premier lot":"Confirm and send first batch","Envoyer le prochain lot (20 e-mails)":"Send next batch (20 emails)",
"Suivi des destinataires (100 derniers)":"Recipient tracking (latest 100)","Aucune campagne enregistrée.":"No campaigns recorded."
});
UI_TRANSLATIONS["ln"].update({
"COMMUNICATION INSTITUTIONNELLE":"NSANGO YA EBONGISELI","Campagnes e-mail":"Bituluku ya email",
"Créer une campagne":"Kosala etuluku ya email","Titre interne":"Motó ya kati","Objet du courriel":"Likambo ya email","Province ciblée (facultatif)":"Etuka oyo eponami (soki esengeli)",
"Tous les membres approuvés":"Bandimi nyonso oyo bandimami","Message":"Nsango","Enregistrer le brouillon":"Kobomba mokanda ya liboso",
"Historique des campagnes":"Lisolo ya bituluku","Aucune campagne enregistrée.":"Etuluku moko te ekomami.",
"Objet":"Likambo","Retour aux campagnes":"Kozonga na bituluku","Destinataires":"Bato oyo bazwi","Envoyés":"Etindami","Échecs":"Mabunga","Restants":"Oyo etikali",
"Contenu du message":"Makambo ya nsango","Envoyer un e-mail de test":"Kotinda email ya komeka","Adresse de test":"Adrɛsi ya komeka","Envoyer le test":"Kotinda komeka",
"Lancer la campagne":"Kobanda etuluku","Confirmer et envoyer le premier lot":"Kondimisa mpe kotinda eteni ya liboso","Envoyer le prochain lot (20 e-mails)":"Kotinda eteni ekoya (email 20)",
"Suivi des destinataires (100 derniers)":"Kolandela bato oyo bazwi (100 ya nsuka)"
});


UI_TRANSLATIONS["en"].update({
"SÉCURITÉ DU COMPTE ADMINISTRATEUR":"ADMINISTRATOR ACCOUNT SECURITY",
"Sécurisez votre premier accès":"Secure your first sign-in",
"Modifier mon mot de passe":"Change my password",
"14 caractères minimum. Privilégiez une phrase secrète longue, unique et difficile à deviner.":"At least 14 characters. Use a long, unique and hard-to-guess passphrase.",
"Enregistrer mon mot de passe sécurisé":"Save my secure password",
"Mot de passe actuel":"Current password","Nouveau mot de passe":"New password","Confirmer le nouveau mot de passe":"Confirm new password",
"Pour protéger votre compte administrateur, choisissez maintenant un mot de passe personnel. Cette étape est obligatoire avant d'accéder au tableau de bord.":"To protect your administrator account, choose a personal password now. This step is required before accessing the dashboard.",
"Choisissez un nouveau mot de passe confidentiel pour votre compte.":"Choose a new confidential password for your account."
});
UI_TRANSLATIONS["ln"].update({
"SÉCURITÉ DU COMPTE ADMINISTRATEUR":"BOBATELI YA COMPTE YA MOKAMBI",
"Sécurisez votre premier accès":"Batela kokota na yo ya liboso",
"Modifier mon mot de passe":"Kobongola mot de sekele na ngai",
"Mot de passe actuel":"Mot de sekele ya sikoyo","Nouveau mot de passe":"Mot de sekele ya sika","Confirmer le nouveau mot de passe":"Kondimisa mot de sekele ya sika",
"Enregistrer mon mot de passe sécurisé":"Kobomba mot de sekele na ngai",
"Choisissez un nouveau mot de passe confidentiel pour votre compte.":"Pona mot de sekele ya sika mpo na compte na yo."
});


UI_TRANSLATIONS["en"].update({
"Un espace prêt à accueillir les vidéos, directs et publications des comptes officiels du parti.":"A space for videos, live streams and posts from the party's official accounts.",
"ESPACE VIDÉO OFFICIEL":"OFFICIAL VIDEO AREA","Vidéos et reportages":"Videos and reports",
"Les vidéos officielles seront intégrées depuis les chaînes et pages authentifiées du PUNA.":"Official videos will be embedded from verified PUNA channels and pages.",
"En attente du lien officiel":"Awaiting official link","Facebook & publications":"Facebook & posts","Flux officiel du parti":"Official party feed",
"Les publications Facebook publiques pourront être affichées après confirmation de l’adresse exacte de la page officielle.":"Public Facebook posts can be displayed after the exact official page address is confirmed.",
"Page à confirmer":"Page to be confirmed","YouTube & autres médias":"YouTube & other media","Chaînes et contenus vidéo":"Channels and video content",
"Les liens YouTube, vidéos d’activités et albums photo seront ajoutés sans intégrer de comptes tiers non vérifiés.":"YouTube links, activity videos and photo albums will be added without embedding unverified third-party accounts.",
"Chaîne à confirmer":"Channel to be confirmed","Autres sources de presse :":"Other press sources:",
"Les publications officielles seront mises à disposition après leur intégration et validation.":"Official publications will be made available after integration and validation.",
"Texte fondateur et dispositions statutaires.":"Founding text and statutory provisions.","Règles de fonctionnement et procédures internes.":"Operating rules and internal procedures.",
"Vision, priorités et propositions du parti.":"Vision, priorities and party proposals.","Un espace dédié aux communications institutionnelles, événements et annonces officielles.":"A space for institutional communications, events and official announcements.",
"ESPACE DE PUBLICATION":"PUBLICATION AREA","Les actualités officielles du PUNA seront publiées ici.":"Official PUNA news will be published here.",
"Les contenus apparaîtront après validation et publication par les responsables habilités.":"Content will appear after review and publication by authorized officials.",
"À VENIR":"COMING SOON","RESTONS EN CONTACT":"STAY IN TOUCH","Une question sur le PUNA ?":"A question about PUNA?",
"Contactez le canal institutionnel du projet pour obtenir des informations vérifiées.":"Contact the project's institutional channel for verified information.",
"Voir les coordonnées":"View contact details","AGENDA INSTITUTIONNEL":"INSTITUTIONAL CALENDAR","Prochaines activités":"Upcoming activities",
"Les réunions et événements publiés par les services habilités apparaîtront dans cet agenda.":"Meetings and events published by authorized departments will appear in this calendar.",
"Lieu":"Location","Aucune activité publique n’a encore été publiée dans l’agenda.":"No public activities have been published in the calendar yet.",
"CONTACT INSTITUTIONNEL":"INSTITUTIONAL CONTACT","Restons connectés.":"Let's stay connected.","Pour toute demande d’information institutionnelle :":"For institutional information requests:",
"Coordonnées officielles à confirmer":"Official contact details to be confirmed",
"Les numéros et adresses seront publiés après validation par le Secrétariat général.":"Phone numbers and addresses will be published after approval by the General Secretariat.",
"Plateforme institutionnelle en cours de mise en place":"Institutional platform under development","Accès espace de gestion réservé":"Restricted management access"
});
UI_TRANSLATIONS["ln"].update({
"ESPACE VIDÉO OFFICIEL":"ESIKA YA VIDEO YA PUNA","Vidéos et reportages":"Bavideo mpe bansango",
"En attente du lien officiel":"Tozali kozela lien ya solo","Facebook & publications":"Facebook mpe mikanda","Flux officiel du parti":"Nsango ya solo ya parti",
"Page à confirmer":"Lokasa esengeli kondimisama","YouTube & autres médias":"YouTube mpe bapanzi-nsango mosusu","Chaînes et contenus vidéo":"Bachaine mpe makambo ya video",
"Autres sources de presse :":"Bapanzi-nsango mosusu:","Texte fondateur et dispositions statutaires.":"Mokanda ya ebandeli mpe mibeko ya parti.",
"Règles de fonctionnement et procédures internes.":"Mibeko ya mosala mpe ndenge ya kosala na kati.","Vision, priorités et propositions du parti.":"Emoneli, makambo ya liboso mpe makanisi ya parti.",
"ESPACE DE PUBLICATION":"ESIKA YA MIKANDA","À VENIR":"EKoya","RESTONS EN CONTACT":"TIKALA NA BISO",
"Une question sur le PUNA ?":"Ozali na motuna na ntina ya PUNA?","Voir les coordonnées":"Kotala makambo ya kosolola",
"AGENDA INSTITUTIONNEL":"MANAKA YA PUNA","Prochaines activités":"Misala ekoya","Lieu":"Esika",
"CONTACT INSTITUTIONNEL":"KOSOLOLA NA PUNA","Restons connectés.":"Totikala na boyokani.","Pour toute demande d’information institutionnelle :":"Mpo na kosenga nsango ya PUNA:",
"Coordonnées officielles à confirmer":"Makambo ya kosolola esengeli kondimisama","Accès espace de gestion réservé":"Kokota ya boyangeli ezali mpo na bato oyo bandimami"
});


UI_TRANSLATIONS["en"].update({
"Enregistrer un responsable":"Register an official","Membre validé (recommandé)":"Approved member (recommended)",
"Ancien responsable / saisie manuelle":"Former official / manual entry","Nom complet (si non membre)":"Full name (if not a member)",
"Fonction / mandat":"Position / mandate","Importer le portrait (JPG, PNG, WEBP · 2 Mo max.)":"Upload portrait (JPG, PNG, WEBP · 2 MB max.)",
"Date début":"Start date","Date fin":"End date","Biographie":"Biography","Responsabilités & représentation":"Responsibilities & representation",
"Modifier / archiver":"Edit / archive","Membre validé":"Approved member","Nom (si non membre)":"Name (if not a member)",
"Fonction":"Position","Remplacer le portrait (JPG, PNG, WEBP · 2 Mo max.)":"Replace portrait (JPG, PNG, WEBP · 2 MB max.)",
"Début":"Start","Fin":"End","Planifier une activité":"Schedule an activity","Intitulé":"Title","Catégorie":"Category",
"Ajouter au calendrier":"Add to calendar","Calendrier des activités":"Activity calendar","Rédiger une publication":"Write a post",
"Titre":"Title","Image (URL)":"Image (URL)","Résumé":"Summary","Contenu":"Content","Publier sur le site public":"Publish on public website",
"Enregistrer la publication":"Save publication","Publications":"Posts","Ajouter un document institutionnel":"Add an institutional document",
"Déposer le document":"Upload document","Référentiel documentaire":"Document repository","Enregistrer une opération comptable":"Record an accounting transaction",
"Type":"Type","Nature / catégorie":"Type / category","Préciser la nature":"Specify type","Membre concerné (facultatif)":"Related member (optional)",
"Payeur / bénéficiaire":"Payer / beneficiary","Devise":"Currency","Moyen de paiement":"Payment method","Référence de pièce":"Document reference",
"Description / motif":"Description / reason","Enregistrer l’opération":"Record transaction","Registre de trésorerie":"Cash ledger",
"Demandes de cotisation en ligne":"Online contribution requests","Créer un compte de gestion":"Create a management account",
"Comptes habilités":"Authorized accounts","Journal d’audit":"Audit log"
});
UI_TRANSLATIONS["ln"].update({
"Enregistrer un responsable":"Kokoma mokambi","Membre validé (recommandé)":"Mondimi oyo andimami (malamu)",
"Ancien responsable / saisie manuelle":"Mokambi ya kala / kokoma na maboko","Nom complet (si non membre)":"Kombo mobimba (soki azali mondimi te)",
"Fonction / mandat":"Mosala / mandat","Date début":"Mokolo ya kobanda","Date fin":"Mokolo ya kosilisa","Biographie":"Lisolo ya bomoi",
"Responsabilités & représentation":"Mikumba mpe bamonisi","Modifier / archiver":"Kobongola / kobomba na archive",
"Membre validé":"Mondimi andimami","Nom (si non membre)":"Kombo (soki azali mondimi te)","Fonction":"Mosala",
"Début":"Ebandeli","Fin":"Nsuka","Planifier une activité":"Kobongisa mosala","Intitulé":"Motó ya mosala","Catégorie":"Lolenge",
"Ajouter au calendrier":"Kobakisa na manaka","Calendrier des activités":"Manaka ya misala","Rédiger une publication":"Kokoma mokanda",
"Titre":"Motó","Résumé":"Na mokuse","Contenu":"Makambo","Publier sur le site public":"Kobimisa na site ya bato nyonso",
"Enregistrer la publication":"Kobomba mokanda","Publications":"Mikanda","Ajouter un document institutionnel":"Kobakisa mokanda ya PUNA",
"Déposer le document":"Kotinda mokanda","Référentiel documentaire":"Mikanda ya PUNA","Enregistrer une opération comptable":"Kokoma mosala ya mbongo",
"Type":"Lolenge","Nature / catégorie":"Lolenge / eteni","Membre concerné (facultatif)":"Mondimi oyo etali (soki esengeli)",
"Payeur / bénéficiaire":"Moto oyo afuti / azwi","Devise":"Mbongo","Moyen de paiement":"Nzela ya kofuta","Référence de pièce":"Nimero ya mokanda",
"Description / motif":"Ndimbola / ntina","Enregistrer l’opération":"Kobomba mosala ya mbongo","Registre de trésorerie":"Kaye ya mbongo",
"Demandes de cotisation en ligne":"Masengi ya makabo na internet","Créer un compte de gestion":"Kosala compte ya boyangeli",
"Comptes habilités":"Ba compte oyo endimami","Journal d’audit":"Mokanda ya botali"
});


UI_TRANSLATIONS["en"].update({
"SÉCURISATION DU COMPTE":"ACCOUNT SECURITY","Un espace privé,":"A private space,","un accès personnel.":"personal access.",
"Remplacez votre mot de passe provisoire avant de poursuivre.":"Replace your temporary password before continuing.",
"NOUVEAU MOT DE PASSE":"NEW PASSWORD","Première connexion":"First sign-in","Modifier mon accès":"Change my access",
"Choisissez au moins 10 caractères. Évitez de réutiliser un mot de passe déjà utilisé ailleurs.":"Choose at least 10 characters. Do not reuse a password used elsewhere.",
"Confirmer le mot de passe":"Confirm password","Enregistrer mon mot de passe":"Save my password"
});
UI_TRANSLATIONS["ln"].update({
"SÉCURISATION DU COMPTE":"BOBATELI YA COMPTE","Un espace privé,":"Esika ya sekele,","un accès personnel.":"kokota ya yo moko.",
"Remplacez votre mot de passe provisoire avant de poursuivre.":"Bongola mot de sekele ya ntango moke liboso ya kokoba.",
"NOUVEAU MOT DE PASSE":"MOT DE SEKELE YA SIKA","Première connexion":"Kokota ya liboso","Modifier mon accès":"Kobongola kokota na ngai",
"Choisissez au moins 10 caractères. Évitez de réutiliser un mot de passe déjà utilisé ailleurs.":"Pona bilembo 10 to koleka. Salela lisusu te mot de sekele oyo osalelaka esika mosusu.",
"Confirmer le mot de passe":"Kondimisa mot de sekele","Enregistrer mon mot de passe":"Kobomba mot de sekele na ngai"
});

def translate_ui(message):
    language = session.get("language", "fr")
    source = (message or "").strip()
    translations = UI_TRANSLATIONS.get(language, {})
    translated = translations.get(source)
    if translated is None:
        normalized = source.casefold()
        translated = next((value for key, value in translations.items() if key.casefold() == normalized), source)
    return translated

@app.route("/lang/<language>")
def set_language(language):
    language = (language or "").lower()
    if language not in SUPPORTED_LANGUAGES:
        abort(404)
    session["language"] = language
    session.permanent = True
    target = request.args.get("next", "/")
    if not target.startswith("/") or target.startswith("//"):
        target = "/"
    return redirect(target)


UI_TRANSLATIONS["en"].update({
    "Adhésion électronique":"Electronic membership","Nouvelle adhésion locale":"New local membership",
    "Identification personnelle":"Personal identification","Renseignez vos informations essentielles.":"Enter your essential information.",
    "Nom":"Last name","Post-nom":"Middle name","Prénom":"First name","Lieu de naissance":"Place of birth",
    "Date de naissance":"Date of birth","Nationalité":"Nationality","État civil":"Marital status",
    "Sélectionner":"Select","Congolaise":"Congolese","Autre":"Other","Célibataire":"Single",
    "Marié(e)":"Married","Divorcé(e)":"Divorced","Veuf / Veuve":"Widowed",
    "PHOTO":"PHOTO","D’IDENTITÉ":"ID","Importer depuis la galerie":"Upload from gallery",
    "Prendre une photo":"Take a photo","Recadrer / zoomer":"Crop / zoom",
    "Adresse et rattachement géographique":"Address and geographic affiliation",
    "Les subdivisions proposées changent automatiquement selon la province.":"Available subdivisions update automatically based on the province.",
    "Province":"Province","Chef-lieu":"Provincial capital","District":"District","Territoire":"Territory",
    "Commune":"Municipality","Adresse physique":"Physical address","Téléphone":"Phone",
    "E-mail":"Email","Choisir le district":"Choose district","Choisir le territoire":"Choose territory",
    "Choisir la commune":"Choose municipality","Sélectionner une province":"Select a province",
    "Sélection automatique":"Automatic selection","Quartier, avenue, numéro, référence":"Neighborhood, street, number, reference",
    "Parcours et rattachement politique":"Background and political affiliation",
    "Renseignements utiles au dossier d’adhésion.":"Information required for the membership application.",
    "Niveau(x) d’études":"Education level(s)","Primaire":"Primary","Secondaire":"Secondary",
    "1er cycle":"First cycle","2ème cycle":"Second cycle","3ème cycle":"Third cycle",
    "Fédération de rattachement":"Affiliated federation","Votre fédération":"Your federation",
    "Catégorie sollicitée":"Requested category","Membre effectif":"Full member",
    "Membre sympathisant":"Sympathizer member","Déclaration et signature":"Declaration and signature",
    "Confirmez l’exactitude de votre demande.":"Confirm that your application details are accurate.",
    "Signature du candidat":"Applicant signature","Signez avec le doigt, un stylet ou la souris.":"Sign with your finger, a stylus, or the mouse.",
    "Effacer":"Clear","Signez ici":"Sign here","Signature électronique":"Electronic signature",
    "Je confirme l’exactitude des renseignements et autorise leur utilisation pour l’instruction et le suivi administratif de ma demande.":"I confirm that the information is accurate and authorize its use to process and administratively track my application.",
    "Retour aux membres":"Back to members","Enregistrer":"Save","Transmettre ma demande":"Submit my application",
    "Votre cotisation, en toute simplicité.":"Your contribution, made simple.",
    "Enregistrez une demande de cotisation en utilisant votre référence PUNA. La transaction ne sera considérée comme payée qu’après confirmation par le canal officiel.":"Submit a contribution request using your PUNA reference. The transaction is considered paid only after confirmation through the official channel.",
    "Identification du membre":"Member identification","La cotisation est réservée aux membres dont l’adhésion a été validée.":"Contributions are reserved for members whose membership has been approved.",
    "Référence d’adhésion":"Membership reference","Détails de la cotisation":"Contribution details",
    "Indiquez le montant et le moyen de paiement souhaité.":"Enter the amount and your preferred payment method.",
    "Montant de la cotisation":"Contribution amount","Devise":"Currency","Dollar américain (USD)":"US dollar (USD)",
    "Franc congolais (CDF)":"Congolese franc (CDF)","Téléphone du payeur":"Payer phone number",
    "Canal de paiement souhaité":"Preferred payment channel","Demande enregistrée uniquement":"Request recorded only",
    "Virement bancaire":"Bank transfer","Carte bancaire":"Bank card","Information importante":"Important information",
    "Transmettre ma demande":"Submit my request","Mon compte":"My account","Mon statut":"My status",
    "Sécurité":"Security","Protégez votre compte et gardez votre mot de passe confidentiel.":"Protect your account and keep your password confidential.",
    "Changer mon mot de passe":"Change my password","Ma fiche de membre":"My member profile",
    "Mes cotisations":"My contributions","Centre de notifications":"Notification center",
    "En ligne":"Online","Hors ligne":"Offline","Déconnexion":"Log out","Mettre à jour la photo":"Update photo",
    "Enregistrer mes coordonnées":"Save my contact details","Aucune demande de cotisation enregistrée.":"No contribution requests recorded.",
    "Publications réservées aux membres":"Members-only publications","Aucune publication n’est disponible pour le moment.":"No publications are available at this time."
})
UI_TRANSLATIONS["ln"].update({
    "Adhésion électronique":"Kokoma mondimi na nzela ya internet","Nouvelle adhésion locale":"Kokoma mondimi na biro",
    "Identification personnelle":"Komimanyisa","Nom":"Kombo ya libota","Post-nom":"Kombo ya libota ya mibale",
    "Prénom":"Kombo","Lieu de naissance":"Esika obotami","Date de naissance":"Mokolo ya mbotama",
    "Nationalité":"Ekolo","État civil":"Libala","Sélectionner":"Pona","Congolaise":"Congolaise",
    "Autre":"Mosusu","Célibataire":"Monzemba","Marié(e)":"Abalaki","Divorcé(e)":"Aboma libala",
    "Veuf / Veuve":"Mobali to mwasi oyo molongani akufi","Adresse et rattachement géographique":"Adresi mpe etuka",
    "Province":"Etuka","Chef-lieu":"Engumba-mokonzi ya etuka","District":"Distrike",
    "Territoire":"Teritware","Commune":"Komine","Adresse physique":"Adresi ya ndako",
    "Téléphone":"Telefone","E-mail":"Email","Choisir le district":"Pona distrike",
    "Choisir le territoire":"Pona teritware","Choisir la commune":"Pona komine",
    "Parcours et rattachement politique":"Mateya mpe boyokani na parti",
    "Niveau(x) d’études":"Kelasi osali","Primaire":"Eteyelo ya yambo","Secondaire":"Eteyelo ya mibale",
    "Fédération de rattachement":"Federasio na yo","Catégorie sollicitée":"Lolenge ya mondimi",
    "Membre effectif":"Mondimi ya solo","Membre sympathisant":"Mondimi oyo azali kosunga",
    "Déclaration et signature":"Liyebisi mpe sinyatire","Signature du candidat":"Sinyatire ya mokomi",
    "Effacer":"Kolongola","Signez ici":"Tia sinyatire awa","Enregistrer":"Kobomba",
    "Transmettre ma demande":"Tinda bosengi na ngai","Montant de la cotisation":"Motango ya likabo",
    "Devise":"Mbongo","Téléphone du payeur":"Telefone ya moto oyo afuti",
    "Canal de paiement souhaité":"Lolenge ya kofuta","Information importante":"Sango ya ntina",
    "Mon compte":"Konti na ngai","Mon statut":"Ezalela na ngai","Sécurité":"Bobateli",
    "Changer mon mot de passe":"Bobongola mot de sekele","Ma fiche de membre":"Lokasa na ngai ya mondimi",
    "Mes cotisations":"Makabo na ngai","Centre de notifications":"Esika ya bansango",
    "Déconnexion":"Kobima","Mettre à jour la photo":"Bongisa foto","Enregistrer mes coordonnées":"Bomba ba adresse na ngai"
});



UI_TRANSLATIONS["en"].update({
    "ESPACE DE GESTION · PUNA DIGITAL":"MANAGEMENT AREA · PUNA DIGITAL",
    "Organisation territoriale du parti":"Party territorial organization",
    "Les organes provinciaux sont administrés par les Comités Exécutifs Provinciaux.":"Provincial bodies are administered by the Provincial Executive Committees.",
    "Initialiser les 26 Comités Exécutifs Provinciaux":"Initialize the 26 Provincial Executive Committees",
    "Cette opération ajoute uniquement les comités provinciaux manquants et conserve les structures déjà enregistrées.":"This operation adds only missing provincial committees and preserves existing structures.",
    "Ajouter une structure":"Add an organizational unit","Nom de la structure":"Organization name",
    "Organe statutaire":"Statutory body","Choisir":"Choose","Organe national":"National body",
    "Comité Exécutif Provincial":"Provincial Executive Committee","Comité Urbain":"Urban Committee",
    "Comité Communal ou Territorial":"Municipal or Territorial Committee",
    "Comité des Secteurs / Cités / Quartiers urbains":"Sectors / Cities / Urban Neighborhoods Committee",
    "Comité des Groupements / Quartiers / Localités":"Groupings / Neighborhoods / Localities Committee",
    "Cellule urbaine ou localité rurale":"Urban cell or rural locality",
    "Fédération (structure existante)":"Federation (existing structure)","Section (structure existante)":"Section (existing structure)",
    "Localisation":"Location","Rattachement hiérarchique":"Hierarchical affiliation",
    "Aucun / niveau supérieur":"None / top level","Description":"Description",
    "Enregistrer la structure":"Save organizational unit","Répertoire des structures":"Organizational directory",
    "Structure":"Organization","Niveau":"Level","Lieu":"Place","Rattachement":"Parent unit",
    "Actions":"Actions","Gérer":"Manage","Modifier":"Edit","Supprimer":"Delete","Annuler":"Cancel",
    "Responsables":"Officials","Ajouter un responsable":"Add an official","Membre approuvé":"Approved member",
    "Sélectionner un membre":"Select a member","Nom complet":"Full name","Fonction":"Position",
    "Enregistrer":"Save","Aucune structure enregistrée.":"No organizational units recorded.",
    "Aucun responsable enregistré.":"No officials recorded."
})
UI_TRANSLATIONS["ln"].update({
    "Organisation territoriale du parti":"Ebongiseli ya parti na bituka",
    "Les organes provinciaux sont administrés par les Comités Exécutifs Provinciaux.":"Bakambi ya etuka bazali ba Comités Exécutifs Provinciaux.",
    "Initialiser les 26 Comités Exécutifs Provinciaux":"Bobongisa ba Comités Exécutifs Provinciaux 26",
    "Ajouter une structure":"Bakisa eteni ya ebongiseli","Nom de la structure":"Kombo ya eteni",
    "Organe statutaire":"Organe oyo mibeko etali","Province":"Etuka","Localisation":"Esika",
    "Rattachement hiérarchique":"Boyokani ya bokambi","Description":"Ndimbola",
    "Enregistrer la structure":"Bomba eteni ya ebongiseli","Répertoire des structures":"Liste ya biteni ya ebongiseli",
    "Structure":"Eteni ya ebongiseli","Niveau":"Eteni","Lieu":"Esika","Actions":"Misala",
    "Gérer":"Kotambwisa","Modifier":"Kobongola","Supprimer":"Kolongola","Annuler":"Kozongisa",
    "Ajouter un responsable":"Bakisa mokambi","Nom complet":"Kombo mobimba","Fonction":"Mosala",
    "Enregistrer":"Kobomba"
})


@app.context_processor
def inject_branding():
    social_keys = ("facebook", "instagram", "youtube", "tiktok", "x", "linkedin", "whatsapp")
    social_links = dict.fromkeys(social_keys, "")
    for setting in ApplicationSetting.query.filter(ApplicationSetting.key.in_(["social_"+k for k in social_keys])):
        value = (setting.value or "").strip()
        try:
            parsed = urllib.parse.urlsplit(value)
        except ValueError:
            continue
        if parsed.scheme == "https" and parsed.hostname and (parsed.path.strip("/") or parsed.query):
            social_links[setting.key[7:]] = value
    contact_info = {key: (ApplicationSetting.query.filter_by(key="contact_" + key).first().value or "").strip() if ApplicationSetting.query.filter_by(key="contact_" + key).first() else "" for key in ("email", "phone", "address")}
    return {"branding": _brand_values(), "social_links": social_links, "contact_info": contact_info, "tr": translate_ui, "get_flashed_messages": translated_flash_messages, "current_language": session.get("language", "fr"), "language_options": LANGUAGE_LABELS}


@app.after_request
def add_security_headers(response):
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "DENY")
    response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
    response.headers.setdefault("Permissions-Policy", "camera=(), microphone=(), geolocation=()")
    if session.get("admin_authenticated") or session.get("member_account_id") or request.path.startswith(("/api/assistant", "/api/gestion/", "/parametres/cartes", "/gestion", "/connexion", "/membres", "/finances", "/administration", "/espace-membre", "/mot-de-passe-oublie", "/mot-de-passe-reinitialiser")):
        response.headers["Cache-Control"] = "no-store, private"
    return response

class MembershipApplication(db.Model):
    id=db.Column(db.Integer, primary_key=True)
    reference=db.Column(db.String(24), unique=True, nullable=False, index=True)
    first_name=db.Column(db.String(100), nullable=False)
    last_name=db.Column(db.String(120), nullable=False)
    email=db.Column(db.String(180), nullable=False, index=True)
    phone=db.Column(db.String(40), nullable=False, index=True)
    province=db.Column(db.String(100), nullable=False)
    city=db.Column(db.String(100), nullable=False)
    residence_country=db.Column(db.String(100), nullable=False, default="République démocratique du Congo")
    residence_region=db.Column(db.String(120))
    residence_city=db.Column(db.String(120))
    category=db.Column(db.String(30), nullable=False, default="effectif")
    nationality=db.Column(db.String(80), nullable=False, default="Congolaise")
    consent=db.Column(db.Boolean, nullable=False)
    status=db.Column(db.String(24), nullable=False, default="pending")
    created_at=db.Column(db.DateTime(timezone=True), nullable=False, default=lambda:datetime.now(timezone.utc))
    notification_languages=db.Column(db.String(8), default="fr")
    post_nom=db.Column(db.String(120))
    birth_place=db.Column(db.String(160))
    birth_date=db.Column(db.String(20))
    civil_status=db.Column(db.String(40))
    territory=db.Column(db.String(120))
    physical_address=db.Column(db.String(255))
    # Localisation actuelle (province déjà stockée dans province) et origine sont distinctes.
    current_district=db.Column(db.String(120))
    current_territory=db.Column(db.String(120))
    current_commune=db.Column(db.String(120))
    current_locality=db.Column(db.String(160))
    origin_province=db.Column(db.String(100), index=True)
    origin_district=db.Column(db.String(120))
    origin_territory=db.Column(db.String(120))
    origin_commune=db.Column(db.String(120))
    origin_locality=db.Column(db.String(160))
    education_levels=db.Column(db.String(255))
    federation=db.Column(db.String(160))
    engagement_quality=db.Column(db.String(160))
    signature_data=db.Column(db.Text)
    photo_data=db.Column(db.LargeBinary)
    photo_mimetype=db.Column(db.String(80))
    member_number=db.Column(db.String(32), unique=True, index=True)
    reviewed_at=db.Column(db.DateTime(timezone=True))
    review_note=db.Column(db.String(500))

class ContributionRequest(db.Model):
    id=db.Column(db.Integer, primary_key=True)
    reference=db.Column(db.String(24), unique=True, nullable=False, index=True)
    member_reference=db.Column(db.String(24), nullable=False, index=True)
    amount=db.Column(db.Numeric(12,2), nullable=False)
    currency=db.Column(db.String(3), nullable=False)
    method=db.Column(db.String(32), nullable=False)
    payer_phone=db.Column(db.String(40), nullable=False)
    status=db.Column(db.String(24), nullable=False, default="pending")
    provider_transaction=db.Column(db.String(120))
    created_at=db.Column(db.DateTime(timezone=True), nullable=False, default=lambda:datetime.now(timezone.utc))

class GatewayTransaction(db.Model):
    __tablename__ = "payment_gateway_transactions"
    id = db.Column(db.Integer, primary_key=True)
    contribution_id = db.Column(db.Integer, db.ForeignKey("contribution_request.id", ondelete="CASCADE"),
                                unique=True, nullable=False, index=True)
    provider = db.Column(db.String(32), nullable=False, default="malipo")
    provider_charge_id = db.Column(db.String(120), unique=True, index=True)
    public_token = db.Column(db.String(64), unique=True, nullable=False, index=True)
    idempotency_key = db.Column(db.String(64), unique=True, nullable=False)
    network = db.Column(db.String(32), nullable=False)
    amount_minor = db.Column(db.Integer, nullable=False)
    currency = db.Column(db.String(3), nullable=False)
    status = db.Column(db.String(32), nullable=False, default="initializing")
    webhook_event_id = db.Column(db.String(160), unique=True)
    last_error = db.Column(db.String(500))
    created_at = db.Column(db.DateTime(timezone=True), nullable=False, default=lambda: datetime.now(timezone.utc))
    updated_at = db.Column(db.DateTime(timezone=True), nullable=False, default=lambda: datetime.now(timezone.utc))


class DocumentMark(db.Model):
    kind = db.Column(db.String(20), primary_key=True)
    data = db.Column(db.LargeBinary, nullable=False)


class ApplicationSetting(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    key = db.Column(db.String(100), unique=True, nullable=False, index=True)
    value = db.Column(db.String(160), nullable=False)
    updated_at = db.Column(db.DateTime(timezone=True), nullable=False, default=lambda: datetime.now(timezone.utc), onupdate=lambda: datetime.now(timezone.utc))


class PublicCatalogItem(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(120), nullable=False)
    category = db.Column(db.String(80), nullable=False)
    description = db.Column(db.String(500), nullable=False, default="")
    amount = db.Column(db.Numeric(12,2), nullable=False)
    currency = db.Column(db.String(3), nullable=False)
    available = db.Column(db.Boolean, nullable=False, default=True)
    published = db.Column(db.Boolean, nullable=False, default=False, index=True)
    sort_order = db.Column(db.Integer, nullable=False, default=0)
    updated_at = db.Column(db.DateTime(timezone=True), nullable=False,
        default=lambda: datetime.now(timezone.utc), onupdate=lambda: datetime.now(timezone.utc))


class CatalogStock(db.Model):
    item_id = db.Column(db.Integer, db.ForeignKey("public_catalog_item.id"), primary_key=True)
    on_hand = db.Column(db.Integer, nullable=False, default=0)
    reserved = db.Column(db.Integer, nullable=False, default=0)
    threshold = db.Column(db.Integer, nullable=False, default=0)
    alert_email = db.Column(db.String(180), nullable=False, default="")
    low_alerted = db.Column(db.Boolean, nullable=False, default=False)


class CatalogVariant(db.Model):
    item_id = db.Column(db.Integer, db.ForeignKey("public_catalog_item.id"), primary_key=True)
    sku = db.Column(db.String(80), nullable=False, unique=True)
    size = db.Column(db.String(40), nullable=False, default="")
    color = db.Column(db.String(60), nullable=False, default="")
    depot = db.Column(db.String(120), nullable=False, default="")


class CatalogPhoto(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    item_id = db.Column(db.Integer, db.ForeignKey("public_catalog_item.id"), nullable=False, index=True)
    data = db.Column(db.LargeBinary, nullable=False)
    sort_order = db.Column(db.Integer, nullable=False, default=0)


class CatalogStockMovement(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    item_id = db.Column(db.Integer, db.ForeignKey("public_catalog_item.id"), nullable=False, index=True)
    delta = db.Column(db.Integer, nullable=False)
    balance = db.Column(db.Integer, nullable=False)
    reason = db.Column(db.String(120), nullable=False)
    created_at = db.Column(db.DateTime(timezone=True), nullable=False, default=lambda: datetime.now(timezone.utc))


class CatalogTransfer(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    reference = db.Column(db.String(32), nullable=False, unique=True)
    source_id = db.Column(db.Integer, db.ForeignKey("public_catalog_item.id"), nullable=False)
    destination_id = db.Column(db.Integer, db.ForeignKey("public_catalog_item.id"), nullable=False)
    quantity = db.Column(db.Integer, nullable=False)
    note = db.Column(db.String(200), nullable=False, default="")
    actor = db.Column(db.String(120), nullable=False)
    created_at = db.Column(db.DateTime(timezone=True), nullable=False, default=lambda: datetime.now(timezone.utc))


class CatalogStockAlert(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    item_id = db.Column(db.Integer, db.ForeignKey("public_catalog_item.id"), nullable=False, index=True)
    email = db.Column(db.String(180), nullable=False)
    balance = db.Column(db.Integer, nullable=False)
    threshold = db.Column(db.Integer, nullable=False)
    state = db.Column(db.String(16), nullable=False, default="pending")
    created_at = db.Column(db.DateTime(timezone=True), nullable=False, default=lambda: datetime.now(timezone.utc))


class StoreOrder(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    reference = db.Column(db.String(40), unique=True, nullable=False)
    token = db.Column(db.String(64), unique=True, nullable=False)
    checkout_key = db.Column(db.String(64), unique=True, nullable=False)
    lines_json = db.Column(db.Text, nullable=False)
    amount = db.Column(db.Numeric(14,2), nullable=False)
    currency = db.Column(db.String(3), nullable=False)
    customer_name = db.Column(db.String(120), nullable=False)
    email = db.Column(db.String(180), nullable=False)
    phone = db.Column(db.String(20), nullable=False)
    network = db.Column(db.String(32), nullable=False)
    mode = db.Column(db.String(16), nullable=False)
    charge_id = db.Column(db.String(120), unique=True)
    status = db.Column(db.String(24), nullable=False, default="initializing")
    created_at = db.Column(db.DateTime(timezone=True), nullable=False, default=lambda: datetime.now(timezone.utc))


class CatalogReservation(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    order_id = db.Column(db.Integer, db.ForeignKey("store_order.id"), nullable=False, index=True)
    item_id = db.Column(db.Integer, db.ForeignKey("public_catalog_item.id"), nullable=False)
    quantity = db.Column(db.Integer, nullable=False)
    state = db.Column(db.String(16), nullable=False, default="held")
    __table_args__ = (UniqueConstraint("order_id","item_id",name="uq_catalog_reservation_order_item"),)


class BrandAsset(db.Model):
    __tablename__ = "brand_asset"
    id = db.Column(db.Integer, primary_key=True)
    key = db.Column(db.String(24), unique=True, nullable=False, index=True)
    data = db.Column(db.LargeBinary, nullable=False)
    mimetype = db.Column(db.String(80), nullable=False)
    filename = db.Column(db.String(180))
    updated_at = db.Column(db.DateTime(timezone=True), nullable=False, default=lambda: datetime.now(timezone.utc), onupdate=lambda: datetime.now(timezone.utc))



class HomeCarouselSlide(db.Model):
    __tablename__ = "home_carousel_slide"
    id = db.Column(db.Integer, primary_key=True)
    title = db.Column(db.String(140), nullable=False, default="")
    subtitle = db.Column(db.String(260), nullable=False, default="")
    button_text = db.Column(db.String(50), nullable=False, default="")
    button_url = db.Column(db.String(500), nullable=False, default="")
    image_data = db.Column(db.LargeBinary, nullable=False)
    image_mimetype = db.Column(db.String(80), nullable=False)
    image_filename = db.Column(db.String(180))
    sort_order = db.Column(db.Integer, nullable=False, default=0)
    active = db.Column(db.Boolean, nullable=False, default=True)
    created_at = db.Column(db.DateTime(timezone=True), nullable=False, default=lambda: datetime.now(timezone.utc))
    updated_at = db.Column(db.DateTime(timezone=True), nullable=False, default=lambda: datetime.now(timezone.utc), onupdate=lambda: datetime.now(timezone.utc))


def _brand_setting(key, default=""):
    item = ApplicationSetting.query.filter_by(key="brand_" + key).first()
    return item.value if item else default


def _brand_values():
    return {
        "platform_name": _brand_setting("platform_name", "PUNA DIGITAL"),
        "party_name": _brand_setting("party_name", "PARTI DE L’UNITÉ NATIONALE"),
        "slogan": _brand_setting("slogan", "PAIX · AMOUR · TRAVAIL"),
        "primary_color": _brand_setting("primary_color", "#102b67"),
        "secondary_color": _brand_setting("secondary_color", "#c49a2c"),
    }


TARIFF_DEFAULTS = {
    "card_simple_amount": "10000", "card_simple_currency": "CDF",
    "card_vip_amount": "10", "card_vip_currency": "USD",
    "card_honorary_amount": "100", "card_honorary_currency": "USD",
    "dues_simple_amount": "1", "dues_simple_currency": "USD",
    "dues_vip_amount": "10", "dues_vip_currency": "USD",
    "dues_honorary_amount": "100", "dues_honorary_currency": "USD",
}


def _setting_value(key):
    setting = ApplicationSetting.query.filter_by(key=key).first()
    return setting.value if setting else TARIFF_DEFAULTS[key]


def _tariff_settings():
    return {key: _setting_value(key) for key in TARIFF_DEFAULTS}


class MemberAccount(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    member_reference = db.Column(db.String(24), unique=True, nullable=False, index=True)
    username = db.Column(db.String(40), unique=True, nullable=False, index=True)
    password_hash = db.Column(db.String(255), nullable=False)
    must_change_password = db.Column(db.Boolean, nullable=False, default=True)
    active = db.Column(db.Boolean, nullable=False, default=True)
    created_at = db.Column(db.DateTime(timezone=True), nullable=False, default=lambda: datetime.now(timezone.utc))
    last_seen_at = db.Column(db.DateTime(timezone=True), nullable=True)


class MemberPermission(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    account_id = db.Column(db.Integer, db.ForeignKey("member_account.id", ondelete="CASCADE"), unique=True, nullable=False)
    can_view_profile = db.Column(db.Boolean, nullable=False, default=True)
    can_view_contributions = db.Column(db.Boolean, nullable=False, default=True)
    can_view_publications = db.Column(db.Boolean, nullable=False, default=True)


class MemberPublication(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    title = db.Column(db.String(180), nullable=False)
    content = db.Column(db.Text, nullable=False)
    category = db.Column(db.String(60), nullable=False, default="Information")
    published_at = db.Column(db.DateTime(timezone=True), nullable=False, default=lambda: datetime.now(timezone.utc))
    is_published = db.Column(db.Boolean, nullable=False, default=False)


class MemberNotification(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    account_id = db.Column(db.Integer, db.ForeignKey("member_account.id", ondelete="CASCADE"), nullable=False, index=True)
    title = db.Column(db.String(180), nullable=False)
    message = db.Column(db.String(500), nullable=False)
    category = db.Column(db.String(40), nullable=False, default="information")
    target_url = db.Column(db.String(255), nullable=False, default="/espace-membre")
    created_at = db.Column(db.DateTime(timezone=True), nullable=False, default=lambda: datetime.now(timezone.utc))
    read_at = db.Column(db.DateTime(timezone=True))



class EmailCampaign(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    title = db.Column(db.String(160), nullable=False)
    subject = db.Column(db.String(200), nullable=False)
    body = db.Column(db.Text, nullable=False)
    target_group = db.Column(db.String(24), nullable=False, default="approved")
    province = db.Column(db.String(100))
    status = db.Column(db.String(24), nullable=False, default="draft", index=True)
    total_recipients = db.Column(db.Integer, nullable=False, default=0)
    sent_count = db.Column(db.Integer, nullable=False, default=0)
    failed_count = db.Column(db.Integer, nullable=False, default=0)
    created_at = db.Column(db.DateTime(timezone=True), nullable=False, default=lambda: datetime.now(timezone.utc))
    sent_at = db.Column(db.DateTime(timezone=True))


class EmailCampaignRecipient(db.Model):
    __table_args__ = (UniqueConstraint("campaign_id", "email", name="uq_campaign_recipient_email"),)
    id = db.Column(db.Integer, primary_key=True)
    campaign_id = db.Column(db.Integer, db.ForeignKey("email_campaign.id", ondelete="CASCADE"), nullable=False, index=True)
    member_reference = db.Column(db.String(24), nullable=False)
    email = db.Column(db.String(180), nullable=False)
    first_name = db.Column(db.String(100), nullable=False, default="")
    last_name = db.Column(db.String(120), nullable=False, default="")
    member_number = db.Column(db.String(32))
    status = db.Column(db.String(20), nullable=False, default="pending", index=True)
    error_message = db.Column(db.String(300))
    sent_at = db.Column(db.DateTime(timezone=True))

class NotificationDelivery(db.Model):
    """Historique indépendant des envois externes par membre et par canal."""
    __tablename__ = "notification_delivery"
    id = db.Column(db.Integer, primary_key=True)
    member_reference = db.Column(db.String(24), nullable=False, index=True)
    channel = db.Column(db.String(20), nullable=False)
    status = db.Column(db.String(20), nullable=False, default="pending")
    error_message = db.Column(db.String(500))
    created_at = db.Column(db.DateTime(timezone=True), nullable=False, default=lambda: datetime.now(timezone.utc))

class BroadcastCampaign(db.Model):
    __tablename__ = "broadcast_campaign"
    id = db.Column(db.Integer, primary_key=True)
    title = db.Column(db.String(160), nullable=False)
    subject = db.Column(db.String(200), nullable=False)
    body = db.Column(db.Text, nullable=False)
    target_type = db.Column(db.String(30), nullable=False, default="all")
    target_value = db.Column(db.String(180))
    channels = db.Column(db.String(80), nullable=False, default="email")
    status = db.Column(db.String(24), nullable=False, default="draft", index=True)
    total_recipients = db.Column(db.Integer, nullable=False, default=0)
    sent_count = db.Column(db.Integer, nullable=False, default=0)
    failed_count = db.Column(db.Integer, nullable=False, default=0)
    created_at = db.Column(db.DateTime(timezone=True), nullable=False, default=lambda: datetime.now(timezone.utc))
    completed_at = db.Column(db.DateTime(timezone=True))


class BroadcastRecipient(db.Model):
    __tablename__ = "broadcast_recipient"
    __table_args__ = (UniqueConstraint("campaign_id", "member_reference", "channel", name="uq_broadcast_member_channel"),)
    id = db.Column(db.Integer, primary_key=True)
    campaign_id = db.Column(db.Integer, db.ForeignKey("broadcast_campaign.id", ondelete="CASCADE"), nullable=False, index=True)
    member_reference = db.Column(db.String(24), nullable=False, index=True)
    channel = db.Column(db.String(20), nullable=False)
    destination = db.Column(db.String(180), nullable=False)
    first_name = db.Column(db.String(100), nullable=False, default="")
    last_name = db.Column(db.String(120), nullable=False, default="")
    member_number = db.Column(db.String(32))
    status = db.Column(db.String(20), nullable=False, default="pending", index=True)
    error_message = db.Column(db.String(300))
    sent_at = db.Column(db.DateTime(timezone=True))



def _notify_member(member_reference, title, message, category="information", target_url="/espace-membre"):
    account = MemberAccount.query.filter_by(member_reference=member_reference, active=True).first()
    if account:
        db.session.add(MemberNotification(account_id=account.id, title=title[:180], message=message[:500],
            category=category[:40], target_url=target_url[:255]))


def _notify_members_with_publication_access(title):
    accounts = (db.session.query(MemberAccount)
        .join(MemberPermission, MemberPermission.account_id == MemberAccount.id)
        .filter(MemberAccount.active.is_(True), MemberPermission.can_view_publications.is_(True)).all())
    for account in accounts:
        db.session.add(MemberNotification(account_id=account.id, title="Nouvelle publication du PUNA",
            message=title[:500], category="publication", target_url="/espace-membre#publications"))



class AdminUser(db.Model):
    id=db.Column(db.Integer,primary_key=True)
    username=db.Column(db.String(80),unique=True,nullable=False,index=True)
    password_hash=db.Column(db.String(255),nullable=False)
    role=db.Column(db.String(32),nullable=False,default="secretariat")
    active=db.Column(db.Boolean,nullable=False,default=True)
    must_change_password=db.Column(db.Boolean,nullable=False,default=False)
    created_at=db.Column(db.DateTime(timezone=True),nullable=False,default=lambda:datetime.now(timezone.utc))
    profile_photo_data=db.Column(db.LargeBinary)
    profile_photo_mimetype=db.Column(db.String(80))
    display_name=db.Column(db.String(140))
    email=db.Column(db.String(180))
    phone=db.Column(db.String(40))
    last_seen_at=db.Column(db.DateTime(timezone=True),nullable=True)

class MemberDelegation(db.Model):
    account_id = db.Column(db.Integer, db.ForeignKey("member_account.id"), primary_key=True)
    admin_user_id = db.Column(db.Integer, db.ForeignKey("admin_user.id"), nullable=False, unique=True)


class AdminRole(db.Model):
    __tablename__="admin_role"
    id=db.Column(db.Integer,primary_key=True)
    slug=db.Column(db.String(60),unique=True,nullable=False,index=True)
    name=db.Column(db.String(120),nullable=False)
    description=db.Column(db.String(500),nullable=False,default="")
    is_system=db.Column(db.Boolean,nullable=False,default=False)
    active=db.Column(db.Boolean,nullable=False,default=True)
    created_at=db.Column(db.DateTime(timezone=True),nullable=False,default=lambda:datetime.now(timezone.utc))


class AdminPermission(db.Model):
    __tablename__="admin_permission"
    id=db.Column(db.Integer,primary_key=True)
    code=db.Column(db.String(100),unique=True,nullable=False,index=True)
    module=db.Column(db.String(60),nullable=False,index=True)
    action=db.Column(db.String(30),nullable=False)
    label=db.Column(db.String(140),nullable=False)


class AdminRolePermission(db.Model):
    __tablename__="admin_role_permission"
    id=db.Column(db.Integer,primary_key=True)
    role_id=db.Column(db.Integer,db.ForeignKey("admin_role.id",ondelete="CASCADE"),nullable=False,index=True)
    permission_id=db.Column(db.Integer,db.ForeignKey("admin_permission.id",ondelete="CASCADE"),nullable=False,index=True)
    __table_args__=(UniqueConstraint("role_id","permission_id",name="uq_admin_role_permission"),)


class AdminUserRole(db.Model):
    __tablename__="admin_user_role"
    id=db.Column(db.Integer,primary_key=True)
    user_id=db.Column(db.Integer,db.ForeignKey("admin_user.id",ondelete="CASCADE"),nullable=False,index=True)
    role_id=db.Column(db.Integer,db.ForeignKey("admin_role.id",ondelete="CASCADE"),nullable=False,index=True)
    assigned_by=db.Column(db.String(80),nullable=False,default="system")
    assigned_at=db.Column(db.DateTime(timezone=True),nullable=False,default=lambda:datetime.now(timezone.utc))
    __table_args__=(UniqueConstraint("user_id","role_id",name="uq_admin_user_role"),)


class AdminUserPermission(db.Model):
    __tablename__="admin_user_permission"
    id=db.Column(db.Integer,primary_key=True)
    user_id=db.Column(db.Integer,db.ForeignKey("admin_user.id",ondelete="CASCADE"),nullable=False,index=True)
    permission_id=db.Column(db.Integer,db.ForeignKey("admin_permission.id",ondelete="CASCADE"),nullable=False,index=True)
    allowed=db.Column(db.Boolean,nullable=False,default=True)
    assigned_by=db.Column(db.String(80),nullable=False,default="system")
    assigned_at=db.Column(db.DateTime(timezone=True),nullable=False,default=lambda:datetime.now(timezone.utc))
    __table_args__=(UniqueConstraint("user_id","permission_id",name="uq_admin_user_permission"),)




class AdminUserScope(db.Model):
    """Périmètre territorial unique attribué à un compte d'administration."""
    __tablename__="admin_user_scope"
    id=db.Column(db.Integer,primary_key=True)
    user_id=db.Column(db.Integer,db.ForeignKey("admin_user.id",ondelete="CASCADE"),nullable=False,unique=True,index=True)
    scope_type=db.Column(db.String(20),nullable=False,default="national")
    province=db.Column(db.String(100),nullable=True,index=True)
    unit_id=db.Column(db.Integer,db.ForeignKey("organizational_unit.id",ondelete="SET NULL"),nullable=True,index=True)
    assigned_by=db.Column(db.String(80),nullable=False,default="system")
    assigned_at=db.Column(db.DateTime(timezone=True),nullable=False,default=lambda:datetime.now(timezone.utc))
    unit=db.relationship("OrganizationalUnit")


class OrganizationalUnit(db.Model):
    id=db.Column(db.Integer,primary_key=True)
    name=db.Column(db.String(160),nullable=False)
    level=db.Column(db.String(30),nullable=False)
    province=db.Column(db.String(100))
    location=db.Column(db.String(180))
    parent_id=db.Column(db.Integer,db.ForeignKey("organizational_unit.id"))
    description=db.Column(db.Text)
    active=db.Column(db.Boolean,nullable=False,default=True)
    created_at=db.Column(db.DateTime(timezone=True),nullable=False,default=lambda:datetime.now(timezone.utc))
    parent=db.relationship("OrganizationalUnit",remote_side=[id],backref="children")

class PartyOfficial(db.Model):
    id=db.Column(db.Integer,primary_key=True)
    full_name=db.Column(db.String(180),nullable=False)
    title=db.Column(db.String(160),nullable=False)
    member_id=db.Column(db.Integer,db.ForeignKey("membership_application.id"),nullable=True,index=True)
    unit_id=db.Column(db.Integer,db.ForeignKey("organizational_unit.id"))
    portrait_url=db.Column(db.String(500))
    portrait_data=db.Column(db.LargeBinary)
    portrait_mimetype=db.Column(db.String(80))
    sort_order=db.Column(db.Integer,nullable=True)
    biography=db.Column(db.Text)
    start_date=db.Column(db.String(20))
    end_date=db.Column(db.String(20))
    active=db.Column(db.Boolean,nullable=False,default=True)
    created_at=db.Column(db.DateTime(timezone=True),nullable=False,default=lambda:datetime.now(timezone.utc))
    unit=db.relationship("OrganizationalUnit")
    member=db.relationship("MembershipApplication")

OFFICIAL_INITIAL_ORDER = {
    "jean didier bolikango": 1,
    "élysé bokumwana maposo": 2,
    "joséphine pacifique lokumu esemoti": 3,
    "beni kisita bernard": 4,
}


def _official_order():
    return (db.func.coalesce(PartyOfficial.sort_order, 2147483647), PartyOfficial.id.asc())


def _next_official_order():
    return max(4, db.session.query(db.func.max(PartyOfficial.sort_order)).scalar() or 0) + 1


def _official_seed_key(name):
    rank = OFFICIAL_INITIAL_ORDER.get((name or "").strip().casefold())
    return f"official_initial_profile_{rank}" if rank else None


def _remember_official_seed(name):
    key = _official_seed_key(name)
    if key and not ApplicationSetting.query.filter_by(key=key).first():
        db.session.add(ApplicationSetting(key=key, value="done"))


def _official_in_scope(item):
    scope = _admin_scope_record()
    return not scope or scope.scope_type == "national" or bool(
        (item.unit_id and _admin_scope_allows_unit(item.unit_id)) or
        (not item.unit_id and item.member and _admin_scope_allows_member(item.member))
    )


def _read_official_portrait(upload):
    raw = upload.read(2 * 1024 * 1024 + 1)
    if not raw or len(raw) > 2 * 1024 * 1024:
        raise ValueError("Le portrait doit peser 2 Mo maximum.")
    with Image.open(BytesIO(raw)) as image:
        mime = {"JPEG": "image/jpeg", "PNG": "image/png", "WEBP": "image/webp"}.get(image.format)
        if not mime or image.width * image.height > 30_000_000:
            raise ValueError("Image ou dimensions invalides.")
        image.verify()
    return raw, mime


class PartyEvent(db.Model):
    id=db.Column(db.Integer,primary_key=True)
    title=db.Column(db.String(180),nullable=False)
    category=db.Column(db.String(60),nullable=False,default="Activité")
    description=db.Column(db.Text,nullable=False)
    location=db.Column(db.String(180))
    starts_at=db.Column(db.DateTime(timezone=True),nullable=False)
    ends_at=db.Column(db.DateTime(timezone=True))
    status=db.Column(db.String(24),nullable=False,default="planned")
    created_at=db.Column(db.DateTime(timezone=True),nullable=False,default=lambda:datetime.now(timezone.utc))

class PartyNews(db.Model):
    id=db.Column(db.Integer,primary_key=True)
    title=db.Column(db.String(200),nullable=False)
    summary=db.Column(db.String(500),nullable=False)
    content=db.Column(db.Text,nullable=False)
    category=db.Column(db.String(60),nullable=False,default="Actualité")
    image_url=db.Column(db.String(500))
    image_data=db.Column(db.LargeBinary)
    image_mimetype=db.Column(db.String(80))
    is_published=db.Column(db.Boolean,nullable=False,default=False)
    published_at=db.Column(db.DateTime(timezone=True))
    created_at=db.Column(db.DateTime(timezone=True),nullable=False,default=lambda:datetime.now(timezone.utc))

class PartyDocument(db.Model):
    id=db.Column(db.Integer,primary_key=True)
    title=db.Column(db.String(180),nullable=False)
    category=db.Column(db.String(80),nullable=False)
    description=db.Column(db.String(500))
    filename=db.Column(db.String(255),nullable=False)
    mimetype=db.Column(db.String(100),nullable=False)
    file_data=db.Column(db.LargeBinary,nullable=False)
    is_public=db.Column(db.Boolean,nullable=False,default=False)
    uploaded_at=db.Column(db.DateTime(timezone=True),nullable=False,default=lambda:datetime.now(timezone.utc))

class PartyMedia(db.Model):
    __tablename__="party_media"
    id=db.Column(db.Integer,primary_key=True)
    title=db.Column(db.String(180),nullable=False)
    description=db.Column(db.String(800),nullable=False,default="")
    album=db.Column(db.String(120),nullable=False,default="Galerie officielle",index=True)
    media_type=db.Column(db.String(12),nullable=False,index=True)
    filename=db.Column(db.String(255),nullable=False)
    mimetype=db.Column(db.String(100),nullable=False)
    file_data=db.Column(db.LargeBinary,nullable=False)
    thumbnail_data=db.Column(db.LargeBinary)
    thumbnail_mimetype=db.Column(db.String(80))
    is_public=db.Column(db.Boolean,nullable=False,default=False,index=True)
    is_archived=db.Column(db.Boolean,nullable=False,default=False,index=True)
    uploaded_by=db.Column(db.String(80),nullable=False,default="administrateur")
    uploaded_at=db.Column(db.DateTime(timezone=True),nullable=False,default=lambda:datetime.now(timezone.utc))
    published_at=db.Column(db.DateTime(timezone=True))


class InventoryItem(db.Model):
    __tablename__="inventory_item"
    id=db.Column(db.Integer,primary_key=True)
    asset_code=db.Column(db.String(40),unique=True,nullable=False,index=True)
    name=db.Column(db.String(180),nullable=False)
    category=db.Column(db.String(80),nullable=False)
    quantity=db.Column(db.Integer,nullable=False,default=1)
    condition=db.Column(db.String(30),nullable=False,default="bon")
    location=db.Column(db.String(180),nullable=False)
    province=db.Column(db.String(100),nullable=False,default="")
    unit_id=db.Column(db.Integer,db.ForeignKey("organizational_unit.id"),nullable=True,index=True)
    custodian=db.Column(db.String(140),nullable=False,default="")
    acquired_on=db.Column(db.String(20))
    notes=db.Column(db.String(800),nullable=False,default="")
    is_archived=db.Column(db.Boolean,nullable=False,default=False,index=True)
    created_by=db.Column(db.String(80),nullable=False,default="administrateur")
    created_at=db.Column(db.DateTime(timezone=True),nullable=False,default=lambda:datetime.now(timezone.utc))
    updated_at=db.Column(db.DateTime(timezone=True),nullable=False,default=lambda:datetime.now(timezone.utc))


class InventoryMovement(db.Model):
    __tablename__="inventory_movement"
    id=db.Column(db.Integer,primary_key=True)
    item_id=db.Column(db.Integer,db.ForeignKey("inventory_item.id",ondelete="CASCADE"),nullable=False,index=True)
    movement_type=db.Column(db.String(30),nullable=False)
    quantity=db.Column(db.Integer,nullable=False,default=1)
    from_location=db.Column(db.String(180),nullable=False,default="")
    to_location=db.Column(db.String(180),nullable=False,default="")
    responsible=db.Column(db.String(140),nullable=False,default="")
    note=db.Column(db.String(500),nullable=False,default="")
    created_by=db.Column(db.String(80),nullable=False)
    created_at=db.Column(db.DateTime(timezone=True),nullable=False,default=lambda:datetime.now(timezone.utc))


class FinanceEntry(db.Model):
    id=db.Column(db.Integer,primary_key=True)
    entry_type=db.Column(db.String(16),nullable=False)
    category=db.Column(db.String(100),nullable=False)
    description=db.Column(db.String(500),nullable=False)
    amount=db.Column(db.Numeric(14,2),nullable=False)
    currency=db.Column(db.String(3),nullable=False)
    reference=db.Column(db.String(100))
    occurred_at=db.Column(db.DateTime(timezone=True),nullable=False,default=lambda:datetime.now(timezone.utc))
    created_at=db.Column(db.DateTime(timezone=True),nullable=False,default=lambda:datetime.now(timezone.utc))
    voided_at=db.Column(db.DateTime(timezone=True),nullable=True)
    void_reason=db.Column(db.String(500),nullable=True)
    member_reference=db.Column(db.String(24),nullable=True)
    counterparty_name=db.Column(db.String(180),nullable=True)
    payment_method=db.Column(db.String(32),nullable=True)

class AdminTrashEntry(db.Model):
    """Registre des éléments déplacés dans la corbeille administrative."""
    id=db.Column(db.Integer,primary_key=True)
    entity=db.Column(db.String(40),nullable=False,index=True)
    item_id=db.Column(db.Integer,nullable=False,index=True)
    label=db.Column(db.String(240),nullable=False,default="")
    deleted_by=db.Column(db.String(80),nullable=False)
    deleted_at=db.Column(db.DateTime(timezone=True),nullable=False,default=lambda:datetime.now(timezone.utc))
    __table_args__=(UniqueConstraint("entity","item_id",name="uq_admin_trash_entity_item"),)

class AuditLog(db.Model):
    id=db.Column(db.Integer,primary_key=True)
    actor=db.Column(db.String(80),nullable=False)
    action=db.Column(db.String(80),nullable=False)
    entity=db.Column(db.String(80),nullable=False)
    entity_id=db.Column(db.String(40))
    detail=db.Column(db.String(500))
    created_at=db.Column(db.DateTime(timezone=True),nullable=False,default=lambda:datetime.now(timezone.utc))


FINANCE_NATURES = [
    ("cotisation", "Cotisation de membre"),
    ("frais_carte", "Frais de carte de membre"),
    ("don", "Don / contribution volontaire"),
    ("adhesion", "Frais d’adhésion / dossier"),
    ("honoraires_avocat", "Honoraires d’avocat"),
    ("remuneration_agents", "Rémunération / paiement des agents"),
    ("transport", "Transport / déplacement"),
    ("communication", "Communication"),
    ("logistique", "Logistique / organisation"),
    ("fournitures", "Fournitures et consommables"),
    ("loyer", "Loyer / location"),
    ("mission", "Mission / per diem"),
    ("entretien", "Entretien / maintenance"),
    ("autre", "Autre nature (saisie libre)"),
]
FINANCE_PAYMENT_METHODS = [
    ("cash", "Espèces / caisse"),
    ("bank", "Virement / banque"),
    ("mpesa", "M-Pesa"),
    ("airtel_money", "Airtel Money"),
    ("orange_money", "Orange Money"),
    ("other", "Autre moyen"),
]
FINANCE_NATURE_LABELS = dict(FINANCE_NATURES)

ADMIN_ROLES={
 "super_admin":"Administrateur général",
 "secretariat":"Secrétariat général",
 "organisation":"Organisation & structures",
 "communication":"Communication",
 "finances":"Finances",
 "lecture":"Consultation seule"
}

ADMIN_PERMISSION_MODULES={
 "structures":"Structures", "members":"Membres et adhésions", "officials":"Responsables",
 "activities":"Activités", "news":"Actualités", "documents":"Documents",
 "finances":"Finances", "communications":"Communication et diffusion",
 "publications":"Publications membres", "media":"Galerie photos et vidéos", "inventory":"Patrimoine et inventaire", "settings":"Paramètres", "administration":"Administration"
}
ADMIN_PERMISSION_ACTIONS={
 "read":"Consulter", "create":"Créer", "update":"Modifier", "validate":"Valider",
 "publish":"Publier", "archive":"Archiver", "delete":"Supprimer", "manage":"Gérer"
}
LEGACY_ROLE_MODULES={
 "secretariat":{"structures","members","officials","activities","news","documents","publications","communications"},
 "organisation":{"structures","members","officials","activities"},
 "communication":{"news","documents","activities","communications","publications"},
 "finances":{"finances"},
 "lecture":{"structures","members","officials","activities","news","documents","finances","communications","publications"}
}
ROLE_SEED={
 "super_admin":("Administrateur général","Accès intégral au système.",set()),
 "secretariat":("Secrétariat général","Gestion administrative et suivi des adhésions.",LEGACY_ROLE_MODULES["secretariat"]),
 "organisation":("Organisation & structures","Gestion des structures et responsables.",LEGACY_ROLE_MODULES["organisation"]),
 "communication":("Communication","Gestion des publications, actualités et diffusions.",LEGACY_ROLE_MODULES["communication"]),
 "finances":("Finances","Gestion des cotisations et opérations financières.",LEGACY_ROLE_MODULES["finances"]),
 "lecture":("Consultation seule","Accès en lecture seule aux modules autorisés.",LEGACY_ROLE_MODULES["lecture"]),
 "presidence_nationale":("Présidence nationale","Supervision institutionnelle et consultation des rapports.",{"structures","members","officials","activities","news","documents","finances","communications","publications"}),
 "secretaire_permanent":("Secrétaire permanent","Gestion des fiches, adhésions et suivi administratif.",{"members","officials","structures","activities","documents"}),
 "intendance":("Intendance","Gestion du patrimoine, du mobilier et des équipements, sans accès financier.",set()),
 "informaticien":("Informaticien","Assistance technique et administration des accès autorisés.",{"administration","settings"})
}
with app.app_context():
    db.create_all()
    # Migration additive avant la première lecture du modèle.
    official_columns = {c["name"] for c in inspect(db.engine).get_columns("party_official")}
    if "sort_order" not in official_columns:
        with db.engine.begin() as conn:
            conn.execute(text("ALTER TABLE party_official ADD COLUMN sort_order INTEGER"))
    # Initialiser les positions existantes une seule fois. Les autres profils
    # gardent ensuite leur ordre, y compris en cas de changement de nom.
    unranked = PartyOfficial.query.filter(PartyOfficial.sort_order.is_(None)).order_by(
        PartyOfficial.full_name.asc(), PartyOfficial.id.asc()).all()
    next_order = _next_official_order()
    used = {row[0] for row in db.session.query(PartyOfficial.sort_order).filter(
        PartyOfficial.sort_order.isnot(None)).all()}
    for official in unranked:
        rank = OFFICIAL_INITIAL_ORDER.get(official.full_name.strip().casefold())
        if rank is None or rank in used:
            rank = next_order
            next_order += 1
        official.sort_order = rank
        used.add(rank)
        _remember_official_seed(official.full_name)
    db.session.commit()
    # Fiche institutionnelle initiale de Beni Kisita Bernard.
    # Mise à jour idempotente : conserve un portrait déjà téléversé et évite les doublons.
    beni_name="Beni Kisita Bernard"
    beni=PartyOfficial.query.filter(
        db.func.lower(db.func.trim(PartyOfficial.full_name))==beni_name.lower()
    ).order_by(PartyOfficial.id.asc()).first()
    beni_bio="""Beni Kisita Bernard est un cadre du Parti de l’Unité Nationale (PUNA), engagé dans la vie politique congolaise depuis 2011. Selon son curriculum vitae, il a exercé les fonctions de Secrétaire National Adjoint chargé des questions économiques du PUNA de 2018 à 2021, puis celles de Secrétaire Général Adjoint et de membre du Bureau politique des Forces politiques alliées à l’UDPS/Tshisekedi à partir de 2021. Il exerce actuellement, selon les informations communiquées par le parti, les fonctions de Secrétaire Général Adjoint chargé d’Administration.

Titulaire d’une licence en Économie publique de l’Université pédagogique nationale (UPN), obtenue en 2017, il dispose également de formations spécialisées en import-export, en contrôle des marchés publics et en partenariat public-privé.

Son parcours professionnel mentionne une expérience au Ministère du Budget/DGCMP comme expert en contrôle des marchés publics depuis 2022, une fonction de chargé d’études au Cabinet du Ministère du Budget de 2021 à 2026, ainsi qu’une expérience d’administrateur Import/Export chez Orange RDC et Huawei RDC de 2017 à 2021. Il a auparavant exercé comme secrétaire administratif au Cabinet du premier AGR. Katuala Kabakashala de 2014 à 2016.

Son CV mentionne également sa candidature aux élections provinciales de 2023 dans la circonscription de Ngaliema, avec 2 612 voix déclarées.

Ses domaines de formation et de connaissance comprennent la bureautique, le système comptable AGILITY et le logiciel de gestion des stocks MYPIOS. Il parle français et lingala, avec des connaissances partielles en anglais et en kikongo.

Dans ses fonctions de Secrétaire Général Adjoint chargé d’Administration, il participe à la coordination administrative, au suivi du fonctionnement des structures et à l’organisation interne du Parti de l’Unité Nationale."""
    if beni is None and not ApplicationSetting.query.filter_by(key=_official_seed_key(beni_name)).first():
        beni=PartyOfficial(full_name=beni_name,title="Secrétaire Général Adjoint chargé d’Administration",biography=beni_bio,active=True,sort_order=4)
        db.session.add(beni)
    _remember_official_seed(beni_name)
    db.session.commit()
    # Migration additive des champs de résidence internationale (aucune donnée historique supprimée).
    membership_columns={column["name"] for column in inspect(db.engine).get_columns("membership_application")}
    for column_name,column_type in (("residence_country","VARCHAR(100) DEFAULT 'République démocratique du Congo'"),("residence_region","VARCHAR(120)"),("residence_city","VARCHAR(120)")):
        if column_name not in membership_columns:
            db.session.execute(text(f"ALTER TABLE membership_application ADD COLUMN {column_name} {column_type}"))
    db.session.commit()
    # Initialisation additive des permissions : aucun compte ou rôle historique n'est supprimé.
    for module_code,module_label in ADMIN_PERMISSION_MODULES.items():
        for action_code,action_label in ADMIN_PERMISSION_ACTIONS.items():
            permission_code=f"{module_code}.{action_code}"
            if not AdminPermission.query.filter_by(code=permission_code).first():
                db.session.add(AdminPermission(code=permission_code,module=module_code,action=action_code,label=f"{action_label} — {module_label}"))
    db.session.flush()
    for role_slug,(role_name,role_description,role_modules) in ROLE_SEED.items():
        role_record=AdminRole.query.filter_by(slug=role_slug).first()
        is_new_role=role_record is None
        if is_new_role:
            role_record=AdminRole(slug=role_slug,name=role_name,description=role_description,is_system=(role_slug in ADMIN_ROLES))
            db.session.add(role_record); db.session.flush()
        # Les permissions initiales ne sont créées qu'une seule fois : les choix de l'administrateur ne sont jamais réécrasés au redémarrage.
        if is_new_role and role_slug!="super_admin":
            for permission in AdminPermission.query.filter(AdminPermission.module.in_(role_modules)).all():
                if role_slug=="lecture" and permission.action!="read":
                    continue
                if role_slug=="presidence_nationale" and permission.action!="read":
                    continue
                if role_slug=="informaticien" and permission.action not in {"read","update"}:
                    continue
                db.session.add(AdminRolePermission(role_id=role_record.id,permission_id=permission.id))
    db.session.flush()
    media_seed=ApplicationSetting.query.filter_by(key="rbac_media_permissions_seed_20261217").first()
    if not media_seed:
        for role_slug,actions in {"communication":set(ADMIN_PERMISSION_ACTIONS),"secretariat":{"read"},"lecture":{"read"}}.items():
            role_record=AdminRole.query.filter_by(slug=role_slug).first()
            if not role_record: continue
            for action in actions:
                permission=AdminPermission.query.filter_by(code=f"media.{action}").first()
                if permission and not AdminRolePermission.query.filter_by(role_id=role_record.id,permission_id=permission.id).first():
                    db.session.add(AdminRolePermission(role_id=role_record.id,permission_id=permission.id))
        db.session.add(ApplicationSetting(key="rbac_media_permissions_seed_20261217",value="done"))
    inventory_seed=ApplicationSetting.query.filter_by(key="rbac_inventory_permissions_seed_20261217").first()
    if not inventory_seed:
        for role_slug,actions in {"intendance":set(ADMIN_PERMISSION_ACTIONS),"presidence_nationale":{"read"},"secretariat":{"read"}}.items():
            role_record=AdminRole.query.filter_by(slug=role_slug).first()
            if not role_record: continue
            for action in actions:
                permission=AdminPermission.query.filter_by(code=f"inventory.{action}").first()
                if permission and not AdminRolePermission.query.filter_by(role_id=role_record.id,permission_id=permission.id).first():
                    db.session.add(AdminRolePermission(role_id=role_record.id,permission_id=permission.id))
        db.session.add(ApplicationSetting(key="rbac_inventory_permissions_seed_20261217",value="done"))
    for existing_user in AdminUser.query.all():
        legacy_role=AdminRole.query.filter_by(slug=existing_user.role).first()
        if legacy_role and not AdminUserRole.query.filter_by(user_id=existing_user.id,role_id=legacy_role.id).first():
            db.session.add(AdminUserRole(user_id=existing_user.id,role_id=legacy_role.id,assigned_by="migration"))
    db.session.commit()
    # Ne jamais réinitialiser en masse les identifiants des membres au démarrage.
    for key, value in TARIFF_DEFAULTS.items():
        if ApplicationSetting.query.filter_by(key=key).first() is None:
            db.session.add(ApplicationSetting(key=key, value=value))
    db.session.commit()
    # Additive migration for databases created by earlier PUNA DIGITAL versions.
    finance_columns={c["name"] for c in inspect(db.engine).get_columns("finance_entry")}
    with db.engine.begin() as conn:
        if "voided_at" not in finance_columns:
            conn.execute(text("ALTER TABLE finance_entry ADD COLUMN voided_at TIMESTAMP WITH TIME ZONE"))
        if "void_reason" not in finance_columns:
            conn.execute(text("ALTER TABLE finance_entry ADD COLUMN void_reason VARCHAR(500)"))
        if "member_reference" not in finance_columns:
            conn.execute(text("ALTER TABLE finance_entry ADD COLUMN member_reference VARCHAR(24)"))
        if "counterparty_name" not in finance_columns:
            conn.execute(text("ALTER TABLE finance_entry ADD COLUMN counterparty_name VARCHAR(180)"))
        if "payment_method" not in finance_columns:
            conn.execute(text("ALTER TABLE finance_entry ADD COLUMN payment_method VARCHAR(32)"))
    admin_columns={c["name"] for c in inspect(db.engine).get_columns("admin_user")}
    with db.engine.begin() as conn:
        if "must_change_password" not in admin_columns:
            conn.execute(text("ALTER TABLE admin_user ADD COLUMN must_change_password BOOLEAN NOT NULL DEFAULT FALSE"))
        if "profile_photo_data" not in admin_columns:
            conn.execute(text('ALTER TABLE admin_user ADD COLUMN profile_photo_data BYTEA' if db.engine.dialect.name=="postgresql" else 'ALTER TABLE admin_user ADD COLUMN profile_photo_data BLOB'))
        if "profile_photo_mimetype" not in admin_columns:
            conn.execute(text('ALTER TABLE admin_user ADD COLUMN profile_photo_mimetype VARCHAR(80)'))
        if "last_seen_at" not in admin_columns:
            conn.execute(text('ALTER TABLE admin_user ADD COLUMN last_seen_at TIMESTAMP WITH TIME ZONE'))
        if "display_name" not in admin_columns:
            conn.execute(text('ALTER TABLE admin_user ADD COLUMN display_name VARCHAR(140)'))
        if "email" not in admin_columns:
            conn.execute(text('ALTER TABLE admin_user ADD COLUMN email VARCHAR(180)'))
        if "phone" not in admin_columns:
            conn.execute(text('ALTER TABLE admin_user ADD COLUMN phone VARCHAR(40)'))
    account_columns={c["name"] for c in inspect(db.engine).get_columns("member_account")}
    if "last_seen_at" not in account_columns:
        with db.engine.begin() as conn:
            conn.execute(text('ALTER TABLE member_account ADD COLUMN last_seen_at TIMESTAMP WITH TIME ZONE'))
    news_columns={c["name"] for c in inspect(db.engine).get_columns("party_news")}
    with db.engine.begin() as conn:
        if "image_data" not in news_columns:
            conn.execute(text('ALTER TABLE party_news ADD COLUMN image_data BYTEA' if db.engine.dialect.name=="postgresql" else 'ALTER TABLE party_news ADD COLUMN image_data BLOB'))
        if "image_mimetype" not in news_columns:
            conn.execute(text('ALTER TABLE party_news ADD COLUMN image_mimetype VARCHAR(80)'))
    official_columns={c["name"] for c in inspect(db.engine).get_columns("party_official")}
    with db.engine.begin() as conn:
        if "member_id" not in official_columns:
            conn.execute(text('ALTER TABLE party_official ADD COLUMN member_id INTEGER REFERENCES membership_application(id)'))
        if "portrait_data" not in official_columns:
            conn.execute(text('ALTER TABLE party_official ADD COLUMN portrait_data BYTEA' if db.engine.dialect.name=="postgresql" else 'ALTER TABLE party_official ADD COLUMN portrait_data BLOB'))
        if "portrait_mimetype" not in official_columns:
            conn.execute(text('ALTER TABLE party_official ADD COLUMN portrait_mimetype VARCHAR(80)'))
    existing={c["name"] for c in inspect(db.engine).get_columns("membership_application")}
    additions={
      "post_nom":"VARCHAR(120)", "birth_place":"VARCHAR(160)", "birth_date":"VARCHAR(20)", "nationality":"VARCHAR(80) DEFAULT 'Congolaise'",
      "civil_status":"VARCHAR(40)", "territory":"VARCHAR(120)", "physical_address":"VARCHAR(255)",
      "education_levels":"VARCHAR(255)", "federation":"VARCHAR(160)", "engagement_quality":"VARCHAR(160)",
      "signature_data":"TEXT", "photo_data":"BYTEA" if db.engine.dialect.name=="postgresql" else "BLOB",
      "photo_mimetype":"VARCHAR(80)", "member_number":"VARCHAR(32)",
      "reviewed_at":"TIMESTAMP WITH TIME ZONE", "review_note":"VARCHAR(500)",
      "current_district":"VARCHAR(120)", "current_territory":"VARCHAR(120)",
      "current_commune":"VARCHAR(120)", "current_locality":"VARCHAR(160)",
      "origin_province":"VARCHAR(100)", "origin_district":"VARCHAR(120)",
      "origin_territory":"VARCHAR(120)", "origin_commune":"VARCHAR(120)",
      "origin_locality":"VARCHAR(160)", "notification_languages":"VARCHAR(8) DEFAULT 'fr'"
    }
    with db.engine.begin() as conn:
        for name, kind in additions.items():
            if name not in existing:
                conn.execute(text(f'ALTER TABLE membership_application ADD COLUMN "{name}" {kind}'))
        conn.execute(text("CREATE INDEX IF NOT EXISTS ix_membership_application_origin_province ON membership_application (origin_province)"))

def admin_required(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        if not session.get("admin_authenticated"):
            return redirect(url_for("admin_login", next=request.path))
        account_id=session.get("admin_user_id")
        if account_id:
            account=db.session.get(AdminUser,account_id)
            if not account or not account.active:
                session.clear()
                flash("Ce compte administrateur est désactivé. Contactez le responsable technique.","error")
                return redirect(url_for("admin_login"))
            linked=MemberDelegation.query.filter_by(admin_user_id=account.id).first()
            if linked:
                member_account=_current_member_account()
                if not member_account or member_account.id!=linked.account_id or member_account.must_change_password or not _delegation_roles(linked):
                    abort(403)
                if request.endpoint=="admin_change_password":
                    return redirect(url_for("member_change_password"))
                if request.endpoint in {"admin_profile","admin_profile_photo_upload"}:
                    return redirect(url_for("member_portal"))
            session["admin_role"] = "member_delegate" if linked else account.role
            session["admin_username"] = account.username
            account.last_seen_at = datetime.now(timezone.utc)
            db.session.commit()
            if account.must_change_password and request.endpoint != "admin_change_password":
                return redirect(url_for("admin_change_password"))
        return view(*args, **kwargs)
    return wrapped

def _admin_is_superuser():
    if session.get("admin_user_id") and MemberDelegation.query.filter_by(admin_user_id=session["admin_user_id"]).first():
        return False
    if session.get("admin_role")=="super_admin":
        return True
    user_id=session.get("admin_user_id")
    if not user_id:
        return False
    return (db.session.query(AdminUserRole.id).join(AdminRole,AdminRole.id==AdminUserRole.role_id)
        .filter(AdminUserRole.user_id==user_id,AdminRole.slug=="super_admin",AdminRole.active.is_(True)).first() is not None)




def _admin_scope_record(user_id=None):
    if user_id is None:
        user_id=session.get("admin_user_id")
    return AdminUserScope.query.filter_by(user_id=user_id).first() if user_id else None


def _admin_scope_unit_ids(scope):
    """Retourne l'unité affectée et tous ses descendants, sans dépendre d'un CTE propre au SGBD."""
    if not scope or scope.scope_type!="unit" or not scope.unit_id:
        return set()
    rows=OrganizationalUnit.query.with_entities(OrganizationalUnit.id,OrganizationalUnit.parent_id).all()
    children={}
    for unit_id,parent_id in rows:
        children.setdefault(parent_id,set()).add(unit_id)
    result={scope.unit_id}
    pending=[scope.unit_id]
    while pending:
        current=pending.pop()
        for child_id in children.get(current,set()):
            if child_id not in result:
                result.add(child_id); pending.append(child_id)
    return result


def _admin_scope_allows_province(province, user_id=None):
    if _admin_is_superuser(): return True
    scope=_admin_scope_record(user_id)
    if not scope or scope.scope_type=="national": return True
    if scope.scope_type=="province":
        return bool(province and (province or "").strip().casefold()==(scope.province or "").strip().casefold())
    if scope.scope_type=="unit":
        unit=db.session.get(OrganizationalUnit,scope.unit_id) if scope.unit_id else None
        return bool(unit and province and (province or "").strip().casefold()==(unit.province or "").strip().casefold())
    return False


def _admin_scope_allows_unit(unit_id, user_id=None):
    if _admin_is_superuser(): return True
    scope=_admin_scope_record(user_id)
    if not scope or scope.scope_type=="national": return True
    if scope.scope_type=="province":
        unit=db.session.get(OrganizationalUnit,unit_id) if unit_id else None
        return bool(unit and (unit.province or "").strip().casefold()==(scope.province or "").strip().casefold())
    return bool(unit_id and unit_id in _admin_scope_unit_ids(scope)) if scope.scope_type=="unit" else False


def _admin_scope_allows_member(member, user_id=None):
    if _admin_is_superuser(): return True
    scope=_admin_scope_record(user_id)
    if not scope or scope.scope_type=="national": return True
    if scope.scope_type=="province":
        return _admin_scope_allows_province(member.province,user_id)
    if scope.scope_type=="unit":
        unit_ids=_admin_scope_unit_ids(scope)
        if not unit_ids: return False
        allowed_units=OrganizationalUnit.query.filter(OrganizationalUnit.id.in_(unit_ids)).all()
        province_names={(u.province or "").strip().casefold() for u in allowed_units}
        unit_names={(u.name or "").strip().casefold() for u in allowed_units}
        # Le membre doit être explicitement rattaché à l'unité affectée ou à l'un de ses descendants.
        return bool((member.province or "").strip().casefold() in province_names
            and (member.federation or "").strip().casefold() in unit_names)
    return False


def _admin_scope_member_query(query=None):
    scope=_admin_scope_record()
    if query is None: query=MembershipApplication.query
    if _admin_is_superuser() or not scope or scope.scope_type=="national": return query
    if scope.scope_type=="province":
        return query.filter(db.func.lower(MembershipApplication.province)==(scope.province or "").strip().lower())
    if scope.scope_type=="unit":
        allowed_units=OrganizationalUnit.query.filter(OrganizationalUnit.id.in_(_admin_scope_unit_ids(scope))).all()
        if not allowed_units: return query.filter(db.false())
        provinces={ (u.province or "").strip().lower() for u in allowed_units }
        names={ (u.name or "").strip().lower() for u in allowed_units }
        return query.filter(db.func.lower(MembershipApplication.province).in_(provinces),
            db.func.lower(MembershipApplication.federation).in_(names))
    return query.filter(db.false())


def _admin_permission_codes(user_id):
    if not user_id:
        legacy=session.get("admin_role","")
        if legacy=="super_admin":
            return {"*"}
        role=AdminRole.query.filter_by(slug=legacy,active=True).first()
        if not role:
            return set()
        return {row.code for row in db.session.query(AdminPermission.code)
            .join(AdminRolePermission,AdminRolePermission.permission_id==AdminPermission.id)
            .filter(AdminRolePermission.role_id==role.id).all()}
    assigned=(db.session.query(AdminPermission.code)
        .join(AdminRolePermission,AdminRolePermission.permission_id==AdminPermission.id)
        .join(AdminUserRole,AdminUserRole.role_id==AdminRolePermission.role_id)
        .join(AdminRole,AdminRole.id==AdminUserRole.role_id)
        .filter(AdminUserRole.user_id==user_id,AdminRole.active.is_(True)).all())
    codes={row[0] for row in assigned}
    # Compatibilité des comptes créés par d'anciens flux ou scripts : le rôle principal reste une source d'accès tant qu'aucun rôle multiple n'a été attribué.
    if not AdminUserRole.query.filter_by(user_id=user_id).first():
        account=db.session.get(AdminUser,user_id)
        primary_role=AdminRole.query.filter_by(slug=account.role,active=True).first() if account else None
        if primary_role:
            codes.update(row[0] for row in db.session.query(AdminPermission.code)
                .join(AdminRolePermission,AdminRolePermission.permission_id==AdminPermission.id)
                .filter(AdminRolePermission.role_id==primary_role.id).all())
    overrides=(db.session.query(AdminPermission.code,AdminUserPermission.allowed)
        .join(AdminUserPermission,AdminUserPermission.permission_id==AdminPermission.id)
        .filter(AdminUserPermission.user_id==user_id).all())
    for code,allowed in overrides:
        if allowed:
            codes.add(code)
        else:
            codes.discard(code)
    # Verrou absolu : aucune permission financière ne s'applique à un compte qui porte la fonction Intendance.
    is_intendant=db.session.query(AdminUserRole.id).join(AdminRole,AdminRole.id==AdminUserRole.role_id).filter(
        AdminUserRole.user_id==user_id,AdminRole.slug=="intendance",AdminRole.active.is_(True)).first()
    if is_intendant:
        codes={code for code in codes if not code.startswith("finances.")}
    if MemberDelegation.query.filter_by(admin_user_id=user_id).first():
        codes={code for code in codes if not code.startswith("administration.")}
    return codes


def _admin_has_permission(code):
    if _admin_is_superuser():
        return True
    user_id=session.get("admin_user_id")
    if user_id and MemberDelegation.query.filter_by(admin_user_id=user_id).first():
        scope=_admin_scope_record(user_id)
        if code.startswith("administration.") or not scope: return False
        if scope.scope_type!="national" and code.split(".",1)[0] not in {"members","structures","officials","inventory"}: return False
        if code.endswith(".manage"):
            module=code.rsplit(".",1)[0]
            action=_permission_action_for_request(request.endpoint or "")
            if db.session.query(AdminUserPermission.id).join(AdminPermission,AdminPermission.id==AdminUserPermission.permission_id).filter(
                AdminUserPermission.user_id==user_id,AdminUserPermission.allowed.is_(False),
                AdminPermission.code==f"{module}.{action}").first(): return False
    return code in _admin_permission_codes(user_id)


@app.context_processor
def inject_admin_permission_helper():
    name=None
    function=None
    if session.get("admin_role")=="member_delegate":
        account=_current_member_account()
        if account:
            member=MembershipApplication.query.filter_by(reference=account.member_reference).first()
            if member:
                name=f"{member.first_name} {member.last_name}"
                function=_member_function(account,member)
    return {"admin_can":_admin_has_permission,"delegated_display_name":name,"delegated_function":function}


def _permission_module_for_endpoint(endpoint):
    mapping={
      "member_permissions_admin":"members","manage_member_publications":"publications",
      "manage_contributions":"finances","record_local_contribution":"finances",
      "contribution_receipt":"finances","finance_entry_receipt":"finances",
      "manage_home_carousel":"settings","manage_notification_settings":"settings",
      "manage_brand_identity":"settings","manage_tariffs":"finances","manage_public_catalog":"finances","store_orders_admin":"finances",
      "manage_media":"media","update_media":"media","toggle_media_publication":"media","archive_media":"media",
      "manage_inventory":"inventory","update_inventory_item":"inventory","inventory_movement":"inventory","archive_inventory_item":"inventory",
      "manage_broadcasts":"communications","broadcast_detail":"communications",
      "broadcast_send":"communications","manage_email_campaigns":"communications",
      "email_campaign_detail":"communications","email_campaign_test":"communications",
      "email_campaign_send":"communications","manage_member_cards":"members",
      "issue_member_card":"members","carte_membre":"members","carte_membre_qr":"members",
      "local_membership":"members","bulk_membership_actions":"members",
      "gestion_membres":"members","edit_finance_entry":"finances",
      "void_finance_entry":"finances","edit_membership_application":"members",
      "admin_trash":"administration","admin_trash_restore":"administration",
      "admin_trash_delete":"administration","admin_trash_empty":"administration",
      "audit_center":"administration"
    }
    return mapping.get(endpoint)


def _permission_action_for_request(endpoint):
    if request.method=="GET" or endpoint in ("dashboard_search_api","intelligent_assistant_api"):
        return "read"
    if endpoint in {"manage_contributions","bulk_membership_actions","gestion_membres","issue_member_card"}:
        return "validate"
    if endpoint in {"broadcast_send","email_campaign_send","manage_member_publications"}:
        return "publish"
    if endpoint in {"edit_finance_entry","edit_membership_application","manage_tariffs","manage_public_catalog","manage_brand_identity","manage_notification_settings","manage_home_carousel"}:
        return "update"
    if endpoint in {"toggle_media_publication"}:
        return "publish"
    if endpoint=="archive_media" or endpoint=="archive_inventory_item":
        return "archive"
    if endpoint in {"update_media","update_inventory_item","inventory_movement"}:
        return "update"
    if endpoint=="update_media":
        return "update"
    if endpoint in {"void_finance_entry","admin_trash_delete","admin_trash_empty"}:
        return "delete"
    if endpoint.startswith("edit_"):
        return "update"
    return "create"


def role_required(*roles):
    def decorator(view):
        @wraps(view)
        @admin_required
        def wrapped(*args, **kwargs):
            if "super_admin" in roles and len(roles)==1:
                if not _admin_is_superuser():
                    abort(403)
                return view(*args, **kwargs)
            module=_permission_module_for_endpoint(request.endpoint)
            if not module:
                if not any(session.get("admin_role")==role for role in roles):
                    abort(403)
            else:
                action=_permission_action_for_request(request.endpoint)
                if not _admin_has_permission(f"{module}.{action}") and not _admin_has_permission(f"{module}.manage"):
                    abort(403)
            return view(*args, **kwargs)
        return wrapped
    return decorator

def _member_account_for(member, create=False, with_password=False):
    account = MemberAccount.query.filter_by(member_reference=member.reference).first()
    temporary_password = None
    if account is None and create and member.status == "approved" and member.member_number:
        # Secret aléatoire non communiqué : activation via lien individuel.
        account = MemberAccount(
            member_reference=member.reference,
            username=member.member_number,
            password_hash=generate_password_hash(secrets.token_urlsafe(48)),
            must_change_password=True,
            active=True,
        )
        db.session.add(account)
        db.session.flush()
        db.session.add(MemberPermission(account_id=account.id))
        db.session.commit()
    elif account is not None and MemberPermission.query.filter_by(account_id=account.id).first() is None:
        db.session.add(MemberPermission(account_id=account.id))
        db.session.commit()
    return (account, temporary_password) if with_password else account


def _current_member_account():
    account_id = session.get("member_account_id")
    if not account_id:
        return None
    account = db.session.get(MemberAccount, account_id)
    if not account or not account.active:
        session.pop("member_account_id", None)
        return None
    member = MembershipApplication.query.filter_by(reference=account.member_reference, status="approved").first()
    if not member:
        session.pop("member_account_id", None)
        return None
    return account


def member_required(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        account = _current_member_account()
        if account is None:
            return redirect(url_for("member_login", next=request.path))
        if account.must_change_password and request.endpoint != "member_change_password":
            return redirect(url_for("member_change_password"))
        return view(*args, **kwargs)
    return wrapped


def member_permission_required(permission_name):
    def decorator(view):
        @wraps(view)
        @member_required
        def wrapped(*args, **kwargs):
            account = _current_member_account()
            permissions = MemberPermission.query.filter_by(account_id=account.id).first()
            if not permissions:
                permissions = MemberPermission(account_id=account.id)
                db.session.add(permissions)
                db.session.commit()
            if not getattr(permissions, permission_name, False):
                abort(403)
            return view(*args, **kwargs)
        return wrapped
    return decorator


@app.route("/connexion", methods=["GET", "POST"])
def admin_login():
    # No built-in credentials: the administrator must be configured by the operator.
    configured_user = os.environ.get("ADMIN_USERNAME", "").strip()
    password_hash = os.environ.get("ADMIN_PASSWORD_HASH", "").strip()
    if request.method == "POST":
        username = request.form.get("username", "").strip()
        password = request.form.get("password", "")
        db_user=AdminUser.query.filter_by(username=username,active=True).first()
        # Le compte issu de Railway est migré en base dès sa première authentification.
        # Après migration, seule la version en base fait foi afin que le nouveau mot de passe remplace l'ancien.
        env_match=bool(db_user is None and configured_user and password_hash and username==configured_user and check_password_hash(password_hash,password))
        db_match=bool(db_user and not MemberDelegation.query.filter_by(admin_user_id=db_user.id).first()
            and check_password_hash(db_user.password_hash,password))
        if not env_match and not db_match:
            if not configured_user and not AdminUser.query.filter_by(active=True).first():
                flash("Aucun compte administrateur n’est configuré. Contactez le responsable technique.", "error")
                return render_template("login.html", setup_missing=True), 503
            flash("Identifiants incorrects. Veuillez réessayer.", "error")
            return render_template("login.html", setup_missing=False), 401
        if env_match:
            db_user=AdminUser(username=username,password_hash=password_hash,role="super_admin",active=True,must_change_password=True)
            db.session.add(db_user)
            db.session.flush()
        selected_language = session.get("language", "fr")
        session.clear()
        session["language"] = selected_language
        session["admin_authenticated"] = True
        session["admin_username"] = username
        session["admin_role"] = db_user.role
        session["admin_user_id"] = db_user.id
        role_names={"super_admin":"Administrateur général","secretariat":"Secrétariat","organisation":"Responsable de l’organisation","communication":"Responsable de la communication","finances":"Responsable financier","lecture":"Consultation"}
        session["welcome_voice"]={"name":(getattr(db_user,"display_name",None) or username).split()[0],"function":role_names.get(db_user.role,"Membre de l’administration"),"token":secrets.token_urlsafe(10)}
        db_user.last_seen_at = datetime.now(timezone.utc)
        _start_authenticated_session()
        _audit("connexion","administrateur",db_user.id if db_match else "env","Connexion réussie")
        db.session.commit()
        target = request.form.get("next", "")
        parsed = urlparse(target)
        if target.startswith("/") and not target.startswith("//") and not parsed.netloc:
            return redirect(target)
        return redirect(url_for("dashboard"))
    if session.get("admin_authenticated"):
        return redirect(url_for("dashboard"))
    has_db_admin=AdminUser.query.filter_by(active=True).first() is not None
    return render_template("login.html", setup_missing=not (configured_user and password_hash) and not has_db_admin)



def _admin_password_reset_serializer():
    return URLSafeTimedSerializer(app.config["SECRET_KEY"], salt="puna-admin-password-reset-v1")


def _admin_password_reset_account(token, max_age=1800):
    try:
        payload = _admin_password_reset_serializer().loads(token, max_age=max_age)
    except (BadSignature, SignatureExpired):
        return None
    if not isinstance(payload, dict) or not payload.get("id") or not payload.get("credential"):
        return None
    account = db.session.get(AdminUser, payload["id"])
    if not account or not account.active:
        return None
    if MemberDelegation.query.filter_by(admin_user_id=account.id).first(): return None
    current_credential = hashlib.sha256((account.password_hash or "").encode("utf-8")).hexdigest()
    if not secrets.compare_digest(str(payload["credential"]), current_credential):
        return None
    return account


@app.route("/mot-de-passe-oublie", methods=["GET", "POST"])
def admin_forgot_password():
    if request.method == "POST":
        email = request.form.get("email", "").strip().lower()
        if email and re.fullmatch(r"[^\s@]+@[^\s@]+\.[^\s@]+", email):
            account = AdminUser.query.filter(
                db.func.lower(AdminUser.email) == email,
                AdminUser.active.is_(True)
            ).first()
            if account and not MemberDelegation.query.filter_by(admin_user_id=account.id).first():
                credential = hashlib.sha256((account.password_hash or "").encode("utf-8")).hexdigest()
                token = _admin_password_reset_serializer().dumps({
                    "id": account.id,
                    "credential": credential
                })
                base_url = os.environ.get(
                    "PUBLIC_BASE_URL",
                    "https://puna-digital-production-2ce27fab.up.railway.app"
                ).strip().rstrip("/")
                reset_url = base_url + url_for("admin_reset_password", token=token)
                greeting = account.display_name or account.username
                message = (
                    f"Bonjour {greeting},\n\n"
                    "Une demande de réinitialisation du mot de passe de votre compte PUNA DIGITAL a été reçue.\n\n"
                    f"Pour choisir un nouveau mot de passe, ouvrez ce lien sécurisé :\n{reset_url}\n\n"
                    "Ce lien expire dans 30 minutes et ne peut plus être utilisé après le changement du mot de passe. "
                    "Si vous n'êtes pas à l'origine de cette demande, ignorez ce message.\n\n"
                    "PUNA DIGITAL — Parti de l’Unité Nationale"
                )
                _send_member_email(
                    account.email,
                    "PUNA DIGITAL — Réinitialisation de votre mot de passe",
                    message,
                    None,
                    None
                )
        flash(
            "Si un compte actif est associé à cette adresse, un lien de réinitialisation sera envoyé. "
            "Vérifiez aussi vos courriers indésirables.",
            "success"
        )
        return redirect(url_for("admin_forgot_password"))
    return render_template("login.html", recovery_mode="request", setup_missing=False)


@app.route("/mot-de-passe-reinitialiser/<token>", methods=["GET", "POST"])
def admin_reset_password(token):
    account = _admin_password_reset_account(token)
    if account is None:
        flash("Ce lien est invalide ou a expiré. Demandez un nouveau lien de réinitialisation.", "error")
        return redirect(url_for("admin_forgot_password"))
    if request.method == "POST":
        new_password = request.form.get("new_password", "")
        confirm_password = request.form.get("confirm_password", "")
        if len(new_password) < 14:
            flash("Le nouveau mot de passe doit contenir au moins 14 caractères.", "error")
        elif new_password != confirm_password:
            flash("La confirmation du mot de passe ne correspond pas.", "error")
        elif check_password_hash(account.password_hash, new_password):
            flash("Choisissez un mot de passe différent de l'ancien.", "error")
        else:
            account.password_hash = generate_password_hash(new_password)
            account.must_change_password = False
            _audit(
                "réinitialisation mot de passe",
                "administrateur",
                account.id,
                "Mot de passe réinitialisé par lien sécurisé"
            )
            db.session.commit()
            flash("Votre mot de passe a été réinitialisé. Vous pouvez vous connecter.", "success")
            return redirect(url_for("admin_login"))
    return render_template(
        "login.html",
        recovery_mode="reset",
        reset_token=token,
        setup_missing=False
    )


@app.route("/administration/mot-de-passe", methods=["GET","POST"])
@admin_required
def admin_change_password():
    account_id=session.get("admin_user_id")
    account=db.session.get(AdminUser,account_id) if account_id else None
    if account is None:
        flash("Ce compte historique doit être migré par une connexion administrateur valide avant le changement du mot de passe.","error")
        return redirect(url_for("admin_login"))
    if request.method=="POST":
        current=request.form.get("current_password","")
        new=request.form.get("new_password","")
        confirm=request.form.get("confirm_password","")
        if not account.must_change_password and not check_password_hash(account.password_hash,current):
            flash("Le mot de passe actuel est incorrect.","error")
        elif len(new)<14:
            flash("Le nouveau mot de passe doit contenir au moins 14 caractères.","error")
        elif new != confirm:
            flash("La confirmation ne correspond pas.","error")
        elif check_password_hash(account.password_hash,new):
            flash("Choisissez un mot de passe différent de l'ancien.","error")
        else:
            account.password_hash=generate_password_hash(new)
            account.must_change_password=False
            _audit("changement mot de passe","administrateur",account.id,"Mot de passe modifié par son titulaire")
            db.session.commit()
            session["admin_username"]=account.username
            flash("Votre nouveau mot de passe est enregistré. Vous pouvez continuer.","success")
            return redirect(url_for("dashboard"))
    return render_template("admin_change_password.html",first_change=account.must_change_password)




@app.route("/parametres/profil", methods=["GET","POST"])
@app.route("/gestion/profil", methods=["GET","POST"])
@admin_required
def admin_profile():
    account_id=session.get("admin_user_id")
    account=db.session.get(AdminUser,account_id) if account_id else None
    if not account: abort(403)
    if request.method=="POST":
        username=request.form.get("username","").strip()
        display_name=request.form.get("display_name","").strip()
        email=request.form.get("email","").strip().lower()
        phone=request.form.get("phone","").strip()
        if len(username)<4 or len(username)>80:
            flash("L’identifiant doit contenir entre 4 et 80 caractères.","error")
            return redirect(url_for("admin_profile"))
        duplicate=AdminUser.query.filter(AdminUser.username==username,AdminUser.id!=account.id).first()
        if duplicate:
            flash("Cet identifiant est déjà utilisé par un autre compte.","error")
            return redirect(url_for("admin_profile"))
        if email and ("@" not in email or len(email)>180):
            flash("Vérifiez l’adresse e-mail renseignée.","error")
            return redirect(url_for("admin_profile"))
        upload=request.files.get("profile_photo")
        if upload and upload.filename:
            try:
                image=Image.open(upload.stream)
                image=ImageOps.exif_transpose(image).convert("RGB")
                image.thumbnail((640,640))
                output=BytesIO()
                image.save(output,format="JPEG",quality=86,optimize=True)
                account.profile_photo_data=output.getvalue()
                account.profile_photo_mimetype="image/jpeg"
            except Exception:
                flash("Photo invalide. Utilisez une image JPG, PNG ou WebP.","error")
                return redirect(url_for("admin_profile"))
        account.username=username
        account.display_name=display_name[:140] or None
        account.email=email[:180] or None
        account.phone=phone[:40] or None
        session["admin_username"]=username
        db.session.commit()
        _audit("mise à jour profil","administrateur",account.id,"Informations personnelles modifiées")
        db.session.commit()
        flash("Votre profil a été mis à jour.","success")
        return redirect(url_for("admin_profile"))
    return render_template("admin_profile.html",account=account)

@app.route("/gestion/profil/photo", methods=["POST"])
@admin_required
def admin_profile_photo_upload():
    account_id=session.get("admin_user_id")
    account=db.session.get(AdminUser,account_id) if account_id else None
    if not account: abort(403)
    upload=request.files.get("profile_photo")
    if not upload or not upload.filename:
        flash("Choisissez une photo avant de valider.","error")
        return redirect(request.referrer or url_for("dashboard"))
    try:
        image=Image.open(upload.stream)
        image=ImageOps.exif_transpose(image).convert("RGB")
        image.thumbnail((640,640))
        output=BytesIO()
        image.save(output,format="JPEG",quality=86,optimize=True)
        account.profile_photo_data=output.getvalue()
        account.profile_photo_mimetype="image/jpeg"
        db.session.commit()
        flash("Votre photo de profil a été mise à jour.","success")
    except Exception:
        db.session.rollback()
        flash("Image non valide. Utilisez une photo JPG, PNG ou WebP.","error")
    return redirect(request.referrer or url_for("dashboard"))


@app.route("/gestion/profil/photo")
@admin_required
def admin_profile_photo():
    account_id=session.get("admin_user_id")
    account=db.session.get(AdminUser,account_id) if account_id else None
    if not account or not account.profile_photo_data:
        abort(404)
    from flask import Response
    response=Response(account.profile_photo_data,mimetype=account.profile_photo_mimetype or "image/jpeg")
    response.headers["Cache-Control"]="no-store, private"
    response.headers["Content-Disposition"]="inline; filename=photo-profil"
    return response

@app.route("/deconnexion", methods=["POST"])
@admin_required
def admin_logout():
    _audit("déconnexion","administrateur",session.get("admin_user_id"),"Déconnexion volontaire")
    db.session.commit()
    session.clear()
    flash("Vous êtes déconnecté de l’espace de gestion.", "success")
    return redirect(url_for("admin_login"))


@app.route("/espace-membre/mot-de-passe-oublie", methods=["GET", "POST"])
def member_forgot_password():
    if request.method == "POST":
        email = request.form.get("email", "").strip().lower()
        valid_email = bool(email and re.fullmatch(r"[^\s@]+@[^\s@]+\.[^\s@]+", email))
        throttle_key = _member_login_throttle_key(email)
        cutoff = datetime.now(timezone.utc) - __import__("datetime").timedelta(minutes=15)
        attempts = AuditLog.query.filter_by(
            actor=throttle_key, action="demande récupération membre", entity="auth_membre"
        ).filter(AuditLog.created_at >= cutoff).count()
        if valid_email and attempts < 3:
            member = MembershipApplication.query.filter(
                db.func.lower(MembershipApplication.email) == email,
                MembershipApplication.status == "approved",
            ).first()
            account = MemberAccount.query.filter_by(member_reference=member.reference, active=True).first() if member else None
            if account:
                reset_url = url_for("member_reset_password", token=_member_password_reset_token(account), _external=True)
                _send_member_email(
                    member.email,
                    "PUNA DIGITAL — Réinitialisation de votre mot de passe",
                    "Bonjour,\n\nUne demande de réinitialisation a été reçue. "
                    "Ouvrez ce lien personnel pour choisir un nouveau mot de passe :\n"
                    f"{reset_url}\n\nCe lien expire dans 30 minutes et devient inutilisable après le changement. "
                    "Si vous n’êtes pas à l’origine de cette demande, ignorez ce message.\n\nPUNA DIGITAL",
                    None, None,
                )
            db.session.add(AuditLog(actor=throttle_key, action="demande récupération membre",
                entity="auth_membre", entity_id=throttle_key[:40],
                detail="Demande de récupération enregistrée."))
            db.session.commit()
        flash("Si une adhésion validée possède un compte associé à cette adresse, un lien sera envoyé. Vérifiez aussi vos courriers indésirables.", "success")
        return redirect(url_for("member_forgot_password"))
    response = app.make_response(render_template("member_password_recovery.html", mode="request"))
    response.headers["Cache-Control"] = "no-store, no-cache, must-revalidate, max-age=0"
    response.headers["Pragma"] = "no-cache"
    return response


@app.route("/espace-membre/mot-de-passe-reinitialiser/<token>", methods=["GET", "POST"])
def member_reset_password(token):
    account = _member_password_reset_account(token)
    if account is None:
        flash("Ce lien est invalide ou expiré. Demandez un nouveau lien de réinitialisation.", "error")
        return redirect(url_for("member_forgot_password"))
    if request.method == "POST":
        password = request.form.get("new_password", "")
        confirm = request.form.get("confirm_password", "")
        if len(password) < 12:
            flash("Le nouveau mot de passe doit contenir au moins 12 caractères.", "error")
        elif password != confirm:
            flash("Les deux mots de passe ne correspondent pas.", "error")
        elif check_password_hash(account.password_hash, password):
            flash("Choisissez un mot de passe différent de l’ancien.", "error")
        else:
            account.password_hash = generate_password_hash(password)
            account.must_change_password = False
            db.session.commit()
            flash("Votre mot de passe a été réinitialisé. Vous pouvez vous connecter.", "success")
            return redirect(url_for("member_login"))
    return render_template("member_password_recovery.html", mode="reset")


def _member_login_throttle_key(email):
    # Ne stocke ni l'adresse e-mail ni l'adresse IP en clair dans le journal.
    remote = (request.remote_addr or "unknown").strip()
    return hashlib.sha256((str(email or "").lower() + "|" + remote).encode("utf-8")).hexdigest()


def _member_login_is_throttled(key, now=None):
    now = now or datetime.now(timezone.utc)
    cutoff = now - __import__("datetime").timedelta(minutes=15)
    failures = AuditLog.query.filter_by(
        actor=key, action="échec connexion membre", entity="auth_membre"
    ).filter(AuditLog.created_at >= cutoff).count()
    return failures >= 5


def _record_member_login_failure(key):
    db.session.add(AuditLog(
        actor=key, action="échec connexion membre", entity="auth_membre",
        entity_id=key[:40], detail="Tentative de connexion membre refusée."
    ))
    db.session.commit()


@app.route("/espace-membre/connexion", methods=["GET", "POST"])
def member_login():
    if request.method == "POST":
        email = request.form.get("email", "").strip().lower()
        password = request.form.get("password", "")
        throttle_key = _member_login_throttle_key(email)
        if _member_login_is_throttled(throttle_key):
            flash("Trop de tentatives de connexion. Réessayez après 15 minutes.", "error")
            return render_template("member_login.html"), 429
        matching_members = MembershipApplication.query.filter(
            db.func.lower(MembershipApplication.email) == email,
            MembershipApplication.status == "approved",
        ).all() if email else []
        if len(matching_members) > 1:
            _record_member_login_failure(throttle_key)
            flash("Identifiant ou mot de passe incorrect, ou adhésion non validée.", "error")
            return render_template("member_login.html")
        member = matching_members[0] if matching_members else None
        account = MemberAccount.query.filter_by(member_reference=member.reference, active=True).first() if member else None
        if account and member and check_password_hash(account.password_hash, password):
            selected_language = session.get("language", "fr")
            session.clear()
            session["language"] = selected_language
            session["member_account_id"] = account.id
            session["welcome_voice"]={"name":member.first_name,"function":_member_function(account,member),"token":secrets.token_urlsafe(10)}
            account.last_seen_at = datetime.now(timezone.utc)
            db.session.commit()
            _start_authenticated_session()
            if account.must_change_password:
                return redirect(url_for("member_change_password"))
            return redirect(url_for("member_portal"))
        _record_member_login_failure(throttle_key)
        flash("Identifiant ou mot de passe incorrect, ou adhésion non validée.", "error")
    return render_template("member_login.html")


@app.route("/espace-membre/deconnexion", methods=["POST"])
@member_required
def member_logout():
    selected_language = session.get("language", "fr")
    session.clear()
    session["language"] = selected_language
    flash("Vous êtes déconnecté de votre espace membre.", "success")
    return redirect(url_for("member_login"))


@app.route("/espace-membre/mot-de-passe", methods=["GET", "POST"])
@member_required
def member_change_password():
    account = _current_member_account()
    if request.method == "POST":
        new_password = request.form.get("new_password", "")
        confirm = request.form.get("confirm_password", "")
        if len(new_password) < 12:
            flash("Choisissez un mot de passe d’au moins 12 caractères.", "error")
        elif new_password != confirm:
            flash("Les deux mots de passe ne correspondent pas.", "error")
        else:
            account.password_hash = generate_password_hash(new_password)
            account.must_change_password = False
            db.session.commit()
            flash("Votre mot de passe personnel a été enregistré.", "success")
            return redirect(url_for("member_portal"))
    return render_template("member_change_password.html", must_change=account.must_change_password)


@app.route("/espace-membre/profil", methods=["POST"])
@member_permission_required("can_view_profile")
def update_member_profile():
    account = _current_member_account()
    member = MembershipApplication.query.filter_by(reference=account.member_reference, status="approved").first_or_404()
    email = request.form.get("email", "").strip().lower()[:180]
    phone = request.form.get("phone", "").strip()[:40]
    city = request.form.get("city", "").strip()[:100]
    territory = request.form.get("territory", "").strip()[:120]
    physical_address = request.form.get("physical_address", "").strip()[:255]
    education = request.form.get("education_levels", "").strip()[:255]
    if email and not re.fullmatch(r"[^\s@]+@[^\s@]+\.[^\s@]+", email):
        flash("L’adresse e-mail n’est pas valide.", "error")
        return redirect(url_for("member_portal") + "#mon-profil")
    if not phone or not city:
        flash("Le téléphone et la ville sont obligatoires.", "error")
        return redirect(url_for("member_portal") + "#mon-profil")
    member.email = email
    member.phone = phone
    member.city = city
    member.territory = territory
    member.physical_address = physical_address
    member.education_levels = education
    db.session.commit()
    flash("Vos coordonnées personnelles ont été mises à jour.", "success")
    return redirect(url_for("member_portal") + "#mon-profil")


@app.route("/espace-membre/photo", methods=["POST"])
@member_permission_required("can_view_profile")
def update_member_photo():
    account = _current_member_account()
    member = MembershipApplication.query.filter_by(reference=account.member_reference, status="approved").first_or_404()
    photo = request.files.get("photo")
    if not photo or not photo.filename:
        flash("Sélectionnez une photo à téléverser.", "error")
        return redirect(url_for("member_portal") + "#mon-profil")
    data = photo.read(2_000_001)
    mimetype = photo.mimetype or ""
    signatures = {
        "image/jpeg": data.startswith(b"\xff\xd8\xff"),
        "image/png": data.startswith(b"\x89PNG\r\n\x1a\n"),
        "image/webp": len(data) >= 12 and data.startswith(b"RIFF") and data[8:12] == b"WEBP",
    }
    if not data or len(data) > 2_000_000 or not signatures.get(mimetype, False):
        flash("Photo invalide. Utilisez une image JPG, PNG ou WEBP de 2 Mo maximum.", "error")
        return redirect(url_for("member_portal") + "#mon-profil")
    member.photo_data = data
    member.photo_mimetype = mimetype
    db.session.commit()
    flash("Votre photo de profil a été mise à jour.", "success")
    return redirect(url_for("member_portal") + "#mon-profil")


@app.route("/espace-membre/photo")
@member_permission_required("can_view_profile")
def member_profile_photo():
    from flask import Response
    account = _current_member_account()
    member = MembershipApplication.query.filter_by(reference=account.member_reference, status="approved").first_or_404()
    if not member.photo_data or member.photo_mimetype not in {"image/jpeg", "image/png", "image/webp"}:
        abort(404)
    response = Response(member.photo_data, mimetype=member.photo_mimetype)
    response.headers["Cache-Control"] = "no-store, private"
    response.headers["Content-Disposition"] = "inline; filename=photo-profil"
    return response


@app.route("/espace-membre/presence")
@member_required
def member_presence():
    account = _current_member_account()
    account.last_seen_at = datetime.now(timezone.utc)
    db.session.commit()
    return {"status": "online", "last_seen": account.last_seen_at.isoformat()}, 200


@app.route("/espace-membre")
@member_required
def member_portal():
    account = _current_member_account()
    member = MembershipApplication.query.filter_by(reference=account.member_reference, status="approved").first_or_404()
    permissions = MemberPermission.query.filter_by(account_id=account.id).first()
    account.last_seen_at = datetime.now(timezone.utc)
    db.session.commit()
    photo_available = bool(member.photo_data and member.photo_mimetype in {"image/jpeg", "image/png", "image/webp"})
    contributions = ContributionRequest.query.filter_by(member_reference=member.reference).filter(~ContributionRequest.status.like("test_%")).order_by(ContributionRequest.created_at.desc()).all() if permissions and permissions.can_view_contributions else []
    publications = MemberPublication.query.filter_by(is_published=True).order_by(MemberPublication.published_at.desc()).all() if permissions and permissions.can_view_publications else []
    notifications = MemberNotification.query.filter_by(account_id=account.id).order_by(MemberNotification.created_at.desc()).limit(50).all()
    unread_notifications = MemberNotification.query.filter_by(account_id=account.id, read_at=None).count()
    link=db.session.get(MemberDelegation,account.id)
    roles=_delegation_roles(link)
    return render_template("member_portal.html", member=member, account=account, permissions=permissions, contributions=contributions, publications=publications, photo_available=photo_available, notifications=notifications, unread_notifications=unread_notifications,
        member_function=_member_function(account,member), delegation_roles=roles)


def _delegation_roles(link):
    if not link: return []
    admin=db.session.get(AdminUser,link.admin_user_id)
    if not admin or not admin.active: return []
    if not AdminUserScope.query.filter_by(user_id=admin.id).first(): return []
    roles=AdminRole.query.join(AdminUserRole,AdminRole.id==AdminUserRole.role_id).filter(
        AdminUserRole.user_id==admin.id,AdminRole.active.is_(True)).order_by(AdminRole.name).all()
    if any(role.slug=="super_admin" for role in roles): return []
    return roles


def _member_function(account,member):
    roles=_delegation_roles(db.session.get(MemberDelegation,account.id))
    return " · ".join(role.name for role in roles) if roles else (member.engagement_quality or "Membre du Parti")


@app.post("/espace-membre/gestion")
@member_required
def enter_member_management():
    account=_current_member_account()
    link=db.session.get(MemberDelegation,account.id)
    if not _delegation_roles(link): abort(403)
    admin=db.session.get(AdminUser,link.admin_user_id)
    session["admin_authenticated"]=True
    session["admin_user_id"]=admin.id
    session["admin_role"]="member_delegate"
    session["admin_username"]=admin.username
    _audit("accès délégué","habilitation",admin.id,"Connexion via compte membre")
    db.session.commit()
    return redirect(url_for("dashboard"))


@app.post("/espace-membre/gestion/quitter")
@member_required
def leave_member_management():
    if session.get("admin_user_id"):
        link=MemberDelegation.query.filter_by(admin_user_id=session["admin_user_id"],account_id=_current_member_account().id).first()
        if not link: abort(403)
    for key in ("admin_authenticated","admin_user_id","admin_role","admin_username"): session.pop(key,None)
    return redirect(url_for("member_portal"))


@app.post("/membres/<reference>/delegation")
@role_required("super_admin")
def manage_member_delegation(reference):
    member=MembershipApplication.query.filter_by(reference=reference,status="approved").with_for_update().first_or_404()
    account=_member_account_for(member,create=True)
    if not account or not account.active: abort(400)
    link=db.session.get(MemberDelegation,account.id)
    if request.form.get("action")=="revoke":
        if link:
            admin=db.session.get(AdminUser,link.admin_user_id)
            admin.active=False
            AdminUserRole.query.filter_by(user_id=admin.id).delete(synchronize_session=False)
            AdminUserPermission.query.filter_by(user_id=admin.id).delete(synchronize_session=False)
            _notify_member(reference,"Fonction mise à jour","Votre accès de gestion a été retiré.")
            _audit("retrait délégation","membre",member.id,reference)
            db.session.commit()
        return redirect(url_for("member_permissions_admin",reference=reference))
    raw_roles=set(request.form.getlist("role_ids"))
    if not raw_roles or not all(r.isdigit() for r in raw_roles): abort(400)
    roles=AdminRole.query.filter(AdminRole.id.in_([int(r) for r in raw_roles]),AdminRole.active.is_(True)).all()
    if len(roles)!=len(raw_roles) or any(r.slug=="super_admin" for r in roles): abort(400)
    scope_type=request.form.get("scope_type","")
    province=request.form.get("province","").strip()[:100]
    if scope_type not in {"national","province"} or (scope_type=="province" and not province): abort(400)
    catalog={p.code:p for p in AdminPermission.query.filter(AdminPermission.module!="administration").all()}
    selected={code:request.form.get("permission_"+code,"inherit") for code in catalog}
    if any(effect not in {"inherit","allow","deny"} for effect in selected.values()): abort(400)
    if any(r.slug=="intendance" for r in roles):
        finance_role=db.session.query(AdminRolePermission.id).join(AdminPermission,AdminPermission.id==AdminRolePermission.permission_id).filter(
            AdminRolePermission.role_id.in_([r.id for r in roles]),AdminPermission.module=="finances").first()
        if finance_role or any(code.startswith("finances.") and effect=="allow" for code,effect in selected.items()):
            flash("L’Intendance ne peut recevoir aucun accès financier.","error")
            return redirect(url_for("member_permissions_admin",reference=reference))
    if link:
        admin=db.session.get(AdminUser,link.admin_user_id)
    else:
        admin=AdminUser(username="deleg-"+secrets.token_hex(16),password_hash=generate_password_hash(secrets.token_urlsafe(48)),
            role="member_delegate",active=True,must_change_password=False)
        db.session.add(admin)
        db.session.flush()
        db.session.add(MemberDelegation(account_id=account.id,admin_user_id=admin.id))
    admin.active=True
    admin.role="member_delegate"
    admin.display_name=f"{member.first_name} {member.last_name}"[:140]
    AdminUserRole.query.filter_by(user_id=admin.id).delete(synchronize_session=False)
    AdminUserPermission.query.filter_by(user_id=admin.id).delete(synchronize_session=False)
    for role in roles:
        db.session.add(AdminUserRole(user_id=admin.id,role_id=role.id,assigned_by=session.get("admin_username","admin")))
    for code,effect in selected.items():
        if effect!="inherit":
            db.session.add(AdminUserPermission(user_id=admin.id,permission_id=catalog[code].id,allowed=effect=="allow",
                assigned_by=session.get("admin_username","admin")))
    scope=AdminUserScope.query.filter_by(user_id=admin.id).first()
    if not scope:
        scope=AdminUserScope(user_id=admin.id)
        db.session.add(scope)
    scope.scope_type,scope.province,scope.unit_id=scope_type,province if scope_type=="province" else None,None
    scope.assigned_by=session.get("admin_username","admin")
    names=" · ".join(sorted(role.name for role in roles))
    _notify_member(reference,"Fonction et accès mis à jour",f"Votre fonction : {names}. Consultez votre espace membre.")
    _audit("délégation membre","habilitation",member.id,names)
    db.session.commit()
    flash("Fonctions et autorisations mises à jour.","success")
    return redirect(url_for("member_permissions_admin",reference=reference))


@app.route("/membres/<reference>/autorisations", methods=["GET", "POST"])
@role_required("super_admin","secretariat")
def member_permissions_admin(reference):
    member = MembershipApplication.query.filter_by(reference=reference, status="approved").first_or_404()
    if not _admin_scope_allows_member(member): abort(404)
    account = _member_account_for(member, create=True)
    permissions = MemberPermission.query.filter_by(account_id=account.id).first()
    if request.method == "POST":
        permissions.can_view_profile = request.form.get("can_view_profile") == "on"
        permissions.can_view_contributions = request.form.get("can_view_contributions") == "on"
        permissions.can_view_publications = request.form.get("can_view_publications") == "on"
        db.session.commit()
        flash("Les autorisations personnelles du membre ont été mises à jour.", "success")
        return redirect(url_for("member_permissions_admin", reference=reference))
    link=db.session.get(MemberDelegation,account.id) if account else None
    roles=_delegation_roles(link)
    overrides={}
    scope=None
    role_options=[]
    permission_options=[]
    if _admin_is_superuser():
        role_options=AdminRole.query.filter(AdminRole.active.is_(True),AdminRole.slug!="super_admin").order_by(AdminRole.name).all()
        permission_options=AdminPermission.query.filter(AdminPermission.module!="administration").order_by(AdminPermission.module,AdminPermission.action).all()
        if link:
            scope=AdminUserScope.query.filter_by(user_id=link.admin_user_id).first()
            overrides={row[0]:row[1] for row in db.session.query(AdminPermission.code,AdminUserPermission.allowed)
                .join(AdminUserPermission,AdminUserPermission.permission_id==AdminPermission.id).filter(AdminUserPermission.user_id==link.admin_user_id)}
    return render_template("member_permissions_admin.html", member=member, account=account, permissions=permissions,
        delegation_roles=roles,role_options=role_options,permission_options=permission_options,
        assigned_role_ids={r.id for r in roles},overrides=overrides,delegation_scope=scope,
        can_delegate=_admin_is_superuser())


@app.route("/publications-membres", methods=["GET", "POST"])
@role_required("super_admin","communication","secretariat")
def manage_member_publications():
    scope=_admin_scope_record()
    if scope and scope.scope_type!="national":
        abort(403)  # Publications transversales non encore rattachées à un territoire.
    if request.method == "POST":
        action = request.form.get("action", "create")
        if action in {"toggle", "edit"}:
            publication = db.session.get(MemberPublication, request.form.get("publication_id", type=int))
            if not publication:
                abort(404)
            if action == "toggle":
                publication.is_published = not publication.is_published
                if publication.is_published:
                    _notify_members_with_publication_access(publication.title)
                _audit("changement visibilité publication membre", "publication membre", publication.id, publication.title)
                db.session.commit()
                flash("Statut de publication mis à jour.", "success")
                return redirect(url_for("manage_member_publications"))
            title = request.form.get("title", "").strip()
            content = request.form.get("content", "").strip()
            category = request.form.get("category", "Information").strip()[:60] or "Information"
            if not title or not content:
                flash("Le titre et le contenu sont obligatoires.", "error")
                return redirect(url_for("manage_member_publications"))
            publication.title = title[:180]
            publication.content = content
            publication.category = category
            was_published = publication.is_published
            publication.is_published = request.form.get("is_published") == "on"
            if publication.is_published and not was_published:
                _notify_members_with_publication_access(publication.title)
            _audit("modification publication membre", "publication membre", publication.id, publication.title)
            db.session.commit()
            flash("Publication mise à jour.", "success")
            return redirect(url_for("manage_member_publications"))
        title = request.form.get("title", "").strip()
        content = request.form.get("content", "").strip()
        category = request.form.get("category", "Information").strip()[:60] or "Information"
        if not title or not content:
            flash("Le titre et le contenu sont obligatoires.", "error")
        else:
            publication = MemberPublication(title=title[:180], content=content, category=category,
                                            is_published=request.form.get("is_published") == "on")
            db.session.add(publication)
            db.session.flush()
            if publication.is_published:
                _notify_members_with_publication_access(publication.title)
            db.session.commit()
            flash("Publication enregistrée.", "success")
            return redirect(url_for("manage_member_publications"))
    publications = MemberPublication.query.order_by(MemberPublication.published_at.desc()).all()
    return render_template("member_publications_admin.html", publications=publications)



@app.route("/espace-membre/notifications/<int:notification_id>/lue", methods=["POST"])
@member_required
def mark_member_notification_read(notification_id):
    account = _current_member_account()
    notification = MemberNotification.query.filter_by(id=notification_id, account_id=account.id).first_or_404()
    if notification.read_at is None:
        notification.read_at = datetime.now(timezone.utc)
        db.session.commit()
    return redirect(notification.target_url if notification.target_url.startswith("/espace-membre") else url_for("member_portal"))


@app.route("/finances/cotisations", methods=["GET", "POST"])
@role_required("super_admin","finances")
def manage_contributions():
    if not _module_access("finances"): abort(403)
    if request.method == "POST":
        contribution = ContributionRequest.query.filter_by(
            id=request.form.get("contribution_id", type=int)
        ).with_for_update().first_or_404()
        new_status = request.form.get("status", "").strip().lower()
        if new_status not in {"pending", "confirmed", "rejected"}:
            abort(400)
        if contribution.status != "pending":
            flash("Cette demande a déjà été traitée. Aucune nouvelle écriture comptable n’a été créée.", "error")
            return redirect(url_for("manage_contributions"))
        member = MembershipApplication.query.filter_by(
            reference=contribution.member_reference, status="approved"
        ).first()
        if new_status == "confirmed":
            transaction = request.form.get("provider_transaction", "").strip()[:120]
            if not transaction:
                flash("La référence de transaction vérifiée auprès de l’opérateur ou de la banque est obligatoire.", "error")
                return redirect(url_for("manage_contributions"))
            if not member:
                flash("Le membre associé est introuvable ou son adhésion n’est plus active. Vérification manuelle requise.", "error")
                return redirect(url_for("manage_contributions"))
            contribution.provider_transaction = transaction
            entry = FinanceEntry(
                entry_type="income", category="Cotisation membre",
                description=f"Cotisation confirmée pour {member.last_name} {member.first_name}",
                amount=contribution.amount, currency=contribution.currency,
                reference=f"COTISATION-{contribution.reference}"
            )
            db.session.add(entry)
            db.session.flush()
            dues_period=contribution.created_at.astimezone(timezone.utc).strftime("%Y-%m")
            dues_key="dues_period_"+str(member.id)+"_"+dues_period
            dues_setting=ApplicationSetting.query.filter_by(key=dues_key).first()
            if dues_setting: dues_setting.value="paid:"+contribution.reference
            else: db.session.add(ApplicationSetting(key=dues_key,value="paid:"+contribution.reference))
            _audit("confirmation cotisation", "cotisation", contribution.id,
                   f"{contribution.reference} · transaction {transaction} · écriture {entry.id}")
        else:
            if member:
                dues_period=contribution.created_at.astimezone(timezone.utc).strftime("%Y-%m")
                dues_key="dues_period_"+str(member.id)+"_"+dues_period
                dues_setting=ApplicationSetting.query.filter_by(key=dues_key).first()
                if dues_setting and dues_setting.value.endswith(contribution.reference): db.session.delete(dues_setting)
            _audit("rejet cotisation", "cotisation", contribution.id, contribution.reference)
        contribution.status = new_status
        labels = {"confirmed": "confirmée", "rejected": "rejetée"}
        _notify_member(contribution.member_reference, "Mise à jour de votre cotisation",
            f"La demande {contribution.reference} est maintenant {labels[new_status]}",
            "cotisation", "/espace-membre#cotisations")
        db.session.commit()
        if new_status == "confirmed":
            receipt_sent = _send_contribution_receipt(contribution, member)
            flash("Cotisation confirmée et enregistrée en recettes." + (" Reçu envoyé par e-mail." if receipt_sent else " Le reçu n’a pas pu être envoyé par e-mail; la confirmation reste enregistrée."), "success")
        else:
            if member:
                _send_member_email(member.email, "PUNA DIGITAL - Demande de cotisation non confirmée",
                    f"Bonjour {member.first_name},\\nLa demande {contribution.reference} n’a pas été confirmée. Contactez le secrétariat.",
                    f"Statut-{contribution.reference}.pdf",
                    _pdf_document("DEMANDE DE COTISATION NON CONFIRMÉE", [("Référence",contribution.reference),("Statut","Rejetée"),("Montant",f"{contribution.amount} {contribution.currency}")]))
            flash("Demande de cotisation rejetée. Aucune recette n’a été comptabilisée.", "success")
        return redirect(url_for("manage_contributions"))
    contribution_status=request.args.get("status","").strip().lower()
    contribution_query=ContributionRequest.query.filter(~ContributionRequest.status.like("test_%"))
    if contribution_status in {"pending","confirmed","rejected"}:
        contribution_query=contribution_query.filter(ContributionRequest.status==contribution_status)
    contributions = contribution_query.order_by(ContributionRequest.created_at.desc()).limit(500).all()
    approved_members = MembershipApplication.query.filter_by(status="approved").order_by(
        MembershipApplication.last_name.asc(), MembershipApplication.first_name.asc()).all()
    return render_template("contributions_admin.html", contributions=contributions,
        approved_members=approved_members, payment_natures=FINANCE_NATURES,
        payment_methods=FINANCE_PAYMENT_METHODS)





@app.route("/finances/cotisations/locale", methods=["POST"])
@role_required("super_admin","finances")
def record_local_contribution():
    if not _module_access("finances"): abort(403)
    kind=request.form.get("entry_type","income").strip().lower()
    member_ref=request.form.get("member_reference","").strip().upper()
    counterparty=request.form.get("counterparty_name","").strip()[:180]
    nature=request.form.get("payment_nature","").strip()
    custom_nature=request.form.get("custom_nature","").strip()[:100]
    category=custom_nature if nature=="autre" else FINANCE_NATURE_LABELS.get(nature,"")
    currency=request.form.get("currency","").strip().upper()
    method=request.form.get("payment_method","").strip().lower()
    payment_ref=request.form.get("payment_reference","").strip()[:120]
    description=request.form.get("description","").strip()[:500]
    try:
        amount=Decimal(request.form.get("amount","0").replace(",","." )).quantize(Decimal("0.01"))
    except (InvalidOperation,TypeError):
        amount=Decimal("0")
    member=MembershipApplication.query.filter_by(reference=member_ref,status="approved").first() if member_ref else None
    errors=[]
    if kind not in {"income","expense"}: errors.append("Choisissez une recette ou une dépense.")
    if member_ref and not member: errors.append("Le membre sélectionné est introuvable ou son adhésion n’est pas validée.")
    if nature not in FINANCE_NATURE_LABELS: errors.append("Sélectionnez une nature de paiement valide.")
    if nature=="autre" and not custom_nature: errors.append("Précisez la nature de paiement dans le champ libre.")
    if not amount.is_finite() or amount<=0 or amount>Decimal("9999999999.99"): errors.append("Le montant doit être positif et valide.")
    if currency not in {"CDF","USD"}: errors.append("Choisissez une devise valide.")
    if method not in {value for value,_ in FINANCE_PAYMENT_METHODS}: errors.append("Choisissez un moyen de paiement valide.")
    if not member and not counterparty: errors.append("Indiquez le nom du payeur ou du bénéficiaire non membre.")
    if errors:
        for message in errors: flash(message,"error")
        return redirect(url_for("manage_contributions"))
    if member and not counterparty:
        counterparty=(member.last_name+" "+(member.post_nom or "")+" "+member.first_name).strip()[:180]
    if not payment_ref:
        payment_ref="CAISSE-"+datetime.now(timezone.utc).strftime("%Y%m%d")+"-"+secrets.token_hex(3).upper()
    if not description:
        description=f"{category} · {counterparty}"
    # Une cotisation d’un membre validé reste visible dans son espace et donne lieu
    # à un reçu officiel. Les tiers et les autres natures passent au grand livre.
    if kind=="income" and nature=="cotisation" and member:
        ref="PAY-"+secrets.token_hex(5).upper()
        method_name={"cash":"local_cash","bank":"bank","mpesa":"mpesa",
            "airtel_money":"airtel_money","orange_money":"orange_money","other":"other"}[method]
        contribution=ContributionRequest(reference=ref,member_reference=member.reference,
            amount=amount,currency=currency,method=method_name,payer_phone=member.phone,
            status="confirmed",provider_transaction=payment_ref)
        db.session.add(contribution)
        db.session.flush()
        entry=FinanceEntry(entry_type="income",category="Cotisation membre",
            description=description,amount=amount,currency=currency,
            reference=f"COTISATION-{ref}",member_reference=member.reference,
            counterparty_name=counterparty,payment_method=method)
        db.session.add(entry)
        _audit("encaissement local cotisation","cotisation",contribution.id,
            f"{ref} · {amount} {currency} · {payment_ref}")
        _notify_member(member.reference,"Cotisation enregistrée",
            f"Votre cotisation {ref} a été enregistrée par le service financier.",
            "cotisation","/espace-membre#cotisations")
        db.session.commit()
        receipt_sent = _send_contribution_receipt(contribution, member)
        flash("Cotisation du membre enregistrée en recettes. " +
              ("Le reçu PDF a été envoyé par e-mail et est prêt à imprimer." if receipt_sent else
               "Le reçu est prêt à imprimer, mais son envoi par e-mail a échoué; vérifiez la configuration Brevo."),
              "success" if receipt_sent else "warning")
        return redirect(url_for("contribution_receipt",contribution_id=contribution.id,format="a4"))
    entry=FinanceEntry(entry_type=kind,category=category,description=description,
        amount=amount,currency=currency,reference=payment_ref,
        member_reference=member.reference if member else None,
        counterparty_name=counterparty,payment_method=method)
    db.session.add(entry)
    db.session.flush()
    _audit("enregistrement financier local",kind,entry.id,
        f"{category} · {counterparty} · {amount} {currency} · {payment_ref}")
    db.session.commit()
    if kind == "income" and member:
        receipt_sent = _send_finance_entry_receipt(entry, member)
        flash("Recette enregistrée. " +
              ("Le reçu PDF a été envoyé au membre par e-mail." if receipt_sent else
               "Le reçu n’a pas pu être envoyé; vérifiez la configuration Brevo."),
              "success" if receipt_sent else "warning")
    else:
        flash(("Recette" if kind=="income" else "Dépense")+" locale enregistrée dans la comptabilité.","success")
    return redirect(url_for("finances_module"))


@app.route("/finances/cotisations/<int:contribution_id>/recu")
@role_required("super_admin","finances")
def contribution_receipt(contribution_id):
    if not _module_access("finances"): abort(403)
    contribution=db.session.get(ContributionRequest,contribution_id) or abort(404)
    if contribution.status!="confirmed":
        abort(404)
    member=MembershipApplication.query.filter_by(reference=contribution.member_reference,status="approved").first_or_404()
    receipt_format=request.args.get("format","a4").lower()
    if receipt_format not in {"a4","thermal"}:
        abort(400)
    _audit("impression reçu cotisation","cotisation",contribution.id,
        f"{contribution.reference} · format {receipt_format}")
    db.session.commit()
    return render_template("receipt_thermal.html" if receipt_format=="thermal" else "receipt_a4.html",
        contribution=contribution,member=member,doc=_document_settings(),printed_at=datetime.now(timezone.utc))


@app.route("/finances/operation/<int:entry_id>/recu")
@role_required("super_admin","finances")
def finance_entry_receipt(entry_id):
    if not _module_access("finances"): abort(403)
    entry=db.session.get(FinanceEntry,entry_id) or abort(404)
    if entry.entry_type!="income" or entry.voided_at:
        abort(404)
    member=MembershipApplication.query.filter_by(
        reference=entry.member_reference,status="approved").first() if entry.member_reference else None
    receipt_format=request.args.get("format","a4").lower()
    if receipt_format not in {"a4","thermal"}:
        abort(400)
    _audit("impression reçu recette","finance",entry.id,
        f"{entry.reference or 'FIN-'+str(entry.id)} · format {receipt_format}")
    db.session.commit()
    return render_template("finance_entry_receipt.html",entry=entry,member=member,
        receipt_format=receipt_format,doc=_document_settings(),printed_at=datetime.now(timezone.utc))


@app.route("/accueil/carrousel", methods=["GET", "POST"])
@app.route("/parametres/carrousel", methods=["GET", "POST"])
@role_required("super_admin","informaticien")
def manage_home_carousel():
    if request.method == "POST":
        action=request.form.get("action","save")
        if action=="delete":
            slide=db.session.get(HomeCarouselSlide,int(request.form.get("slide_id",0))) or abort(404)
            db.session.delete(slide)
            _audit("suppression diapositive", "carrousel", slide.id, slide.title)
            db.session.commit()
            flash("Diapositive supprimée.", "success")
            return redirect(url_for("manage_home_carousel"))
        if action in ("save","toggle","up","down"):
            slide=db.session.get(HomeCarouselSlide,int(request.form.get("slide_id",0))) if request.form.get("slide_id") else None
            if action=="toggle" and slide:
                slide.active=not slide.active
                _audit("visibilité diapositive", "carrousel", slide.id, "Visible" if slide.active else "Masquée")
            elif action in ("up","down") and slide:
                slides=HomeCarouselSlide.query.order_by(HomeCarouselSlide.sort_order.asc(),HomeCarouselSlide.id.asc()).all()
                idx=slides.index(slide)
                other_idx=idx+(-1 if action=="up" else 1)
                if 0<=other_idx<len(slides):
                    other=slides[other_idx]
                    slide.sort_order,other.sort_order=other.sort_order,slide.sort_order
            else:
                upload=request.files.get("image")
                raw=None
                if upload and upload.filename:
                    raw=upload.read(8*1024*1024+1)
                    if not raw:
                        flash("Le fichier sélectionné est vide. Choisissez une photo valide.", "error")
                        return redirect(url_for("manage_home_carousel"))
                    if len(raw)>8*1024*1024:
                        flash("Chaque image doit peser 8 Mo maximum.", "error")
                        return redirect(url_for("manage_home_carousel"))
                if slide is None and not raw:
                    flash("Choisissez une image valide pour créer une diapositive.", "error")
                    return redirect(url_for("manage_home_carousel"))
                if slide is None:
                    slide=HomeCarouselSlide()
                    db.session.add(slide)
                    slide.sort_order=(db.session.query(db.func.max(HomeCarouselSlide.sort_order)).scalar() or 0)+1
                slide.title=request.form.get("title","").strip()[:140]
                slide.subtitle=request.form.get("subtitle","").strip()[:260]
                slide.button_text=request.form.get("button_text","").strip()[:50]
                slide.button_url=request.form.get("button_url","").strip()[:500]
                if slide.button_url and not (slide.button_url.startswith("/") or re.match(r"^https://",slide.button_url,re.I)):
                    flash("Le lien du bouton doit être interne (/) ou commencer par https://.", "error")
                    db.session.rollback()
                    return redirect(url_for("manage_home_carousel"))
                if raw:
                    try:
                        image=Image.open(BytesIO(raw)); fmt=image.format; w,h=image.size; image.verify()
                        if fmt not in ("PNG","JPEG","WEBP") or w>9000 or h>9000:
                            raise ValueError("format/dimensions")
                    except Exception:
                        flash("Image invalide. Formats acceptés : PNG, JPG et WebP.", "error")
                        db.session.rollback()
                        return redirect(url_for("manage_home_carousel"))
                    slide.image_data=raw
                    slide.image_mimetype={"PNG":"image/png","JPEG":"image/jpeg","WEBP":"image/webp"}[fmt]
                    slide.image_filename=upload.filename[:180]
            if action=="save":
                _audit("enregistrement carrousel", "carrousel", slide.id if slide else None,
                    (slide.title if slide else "Nouvelle diapositive"))
            db.session.commit()
            flash("Carrousel mis à jour.", "success")
        return redirect(url_for("manage_home_carousel"))
    slides=HomeCarouselSlide.query.order_by(HomeCarouselSlide.sort_order.asc(),HomeCarouselSlide.id.asc()).all()
    automatic_officials=PartyOfficial.query.filter_by(active=True).order_by(*_official_order()).all()
    return render_template("home_carousel_admin.html",slides=slides,automatic_officials=automatic_officials)


@app.route("/carrousel/image/<int:slide_id>")
def home_carousel_image(slide_id):
    slide=db.session.get(HomeCarouselSlide,slide_id) or abort(404)
    if not slide.active and not session.get("admin_user_id"):
        abort(404)
    response=send_file(BytesIO(slide.image_data),mimetype=slide.image_mimetype,max_age=0)
    response.headers["Cache-Control"]="public, max-age=300" if slide.active else "no-store"
    return response


@app.route("/parametres/notifications", methods=["GET", "POST"])
@role_required("super_admin","informaticien")
def manage_notification_settings():
    setting_key = "notification_test_phone"
    setting = ApplicationSetting.query.filter_by(key=setting_key).first()
    default_phone = setting.value if setting else "+243821573199"
    registered_members = (MembershipApplication.query.filter(MembershipApplication.status == "approved")
        .order_by(MembershipApplication.last_name.asc(), MembershipApplication.first_name.asc()).all())
    if request.method == "POST":
        action = request.form.get("action", "").strip()
        if action == "save":
            phone = request.form.get("test_phone", "").strip()
            if not _brevo_phone_number(phone):
                flash("Le numéro de test doit être au format international, par exemple +243821573199.", "error")
                return redirect(url_for("manage_notification_settings"))
            if setting is None:
                setting = ApplicationSetting(key=setting_key, value=phone[:160])
                db.session.add(setting)
            else:
                setting.value = phone[:160]
            _audit("modification numéro de test", "paramètres notifications", None, phone)
            db.session.commit()
            flash("Numéro de test enregistré. Il pourra être modifié à tout moment.", "success")
            return redirect(url_for("manage_notification_settings"))

        if action in ("member_test_sms", "member_test_whatsapp", "member_test_email"):
            member = MembershipApplication.query.filter_by(
                id=request.form.get("member_id", type=int), status="approved").first()
            if member is None:
                flash("Sélectionnez un membre déjà validé.", "error")
                return redirect(url_for("manage_notification_settings"))
            message = ("TEST PUNA DIGITAL : vérification du canal de notification pour votre compte membre. "
                       "Ceci est un message de test, aucune action n’est requise.")
            if action == "member_test_sms":
                channel = "SMS"
                ok, detail = _send_member_sms(member.phone, message) if _brevo_phone_number(member.phone) else (False, "Téléphone du membre invalide.")
            elif action == "member_test_whatsapp":
                channel = "WhatsApp"
                ok, detail = (_send_member_whatsapp(member.phone, {"subject":"Test PUNA DIGITAL","message":message[:900]})
                              if _brevo_phone_number(member.phone) else (False, "Téléphone du membre invalide."))
            else:
                channel = "e-mail"
                if not _campaign_email_valid(member.email):
                    ok, detail = False, "Adresse e-mail du membre invalide."
                elif not _email_api_is_configured():
                    ok, detail = False, "Brevo e-mail n’est pas configuré."
                else:
                    ok = _send_member_email(member.email, "[TEST] PUNA DIGITAL - Vérification e-mail", message, None, None)
                    detail = None if ok else "Brevo n’a pas accepté l’envoi."
            _audit("test canal " + channel.lower(), "notifications", member.id,
                   ("accepté" if ok else "échec") + " pour " + member.reference)
            db.session.commit()
            flash(("Test " + channel + " accepté par Brevo pour " + member.first_name + " " + member.last_name + ". Vérifiez la réception.")
                  if ok else ("Test " + channel + " non envoyé : " + (detail or "Vérifiez la configuration Brevo.")),
                  "success" if ok else "error")
            return redirect(url_for("manage_notification_settings"))

        phone = request.form.get("test_phone", "").strip()
        if action in ("test_sms", "test_whatsapp") and not _brevo_phone_number(phone):
            flash("Le numéro de test doit être au format international, par exemple +243821573199.", "error")
            return redirect(url_for("manage_notification_settings"))
        if action in ("test_sms", "test_whatsapp"):
            message = "TEST PUNA DIGITAL : vérification du canal de notification. Ceci est un message de test, aucune action n’est requise."
            if action == "test_sms":
                ok, detail = _send_member_sms(phone, message)
                channel = "SMS"
            else:
                ok, detail = _send_member_whatsapp(phone, {"subject":"Test PUNA DIGITAL","message":message[:900]})
                channel = "WhatsApp"
            _audit("test canal " + channel.lower(), "notifications", None, ("accepté" if ok else "échec") + " vers " + phone)
            db.session.commit()
            flash(channel + (" : demande acceptée par Brevo pour " + phone + "." if ok else " : envoi non accepté. " + (detail or "Vérifiez Brevo.")),
                  "success" if ok else "error")
            return redirect(url_for("manage_notification_settings"))
        if action == "test_email":
            address = request.form.get("test_email", "").strip().lower()
            if not _campaign_email_valid(address):
                flash("Saisissez une adresse e-mail valide pour le test.", "error")
            elif not _email_api_is_configured():
                flash("Brevo e-mail n’est pas configuré. Vérifiez les variables d’environnement.", "error")
            else:
                ok = _send_member_email(address, "[TEST] PUNA DIGITAL - Vérification e-mail",
                    "Ceci est un message de test PUNA DIGITAL. Aucune action n’est requise.", None, None)
                _audit("test canal e-mail", "notifications", None, ("accepté" if ok else "échec") + " vers " + address)
                db.session.commit()
                flash("E-mail de test accepté par Brevo. Vérifiez la boîte de réception et les courriers indésirables." if ok
                      else "Échec e-mail. Vérifiez la configuration Brevo et les journaux Railway.",
                      "success" if ok else "error")
            return redirect(url_for("manage_notification_settings"))
        flash("Action de test inconnue.", "error")
        return redirect(url_for("manage_notification_settings"))
    return render_template("notification_settings.html", test_phone=default_phone, registered_members=registered_members)


@app.route("/parametres/identite", methods=["GET", "POST"])
@role_required("super_admin","informaticien")
def manage_brand_identity():
    keys = ("primary", "admin", "login")
    if request.method == "POST":
        values = {
            "platform_name": request.form.get("platform_name", "").strip()[:80],
            "party_name": request.form.get("party_name", "").strip()[:120],
            "slogan": request.form.get("slogan", "").strip()[:160],
            "primary_color": request.form.get("primary_color", "#102b67").strip(),
            "secondary_color": request.form.get("secondary_color", "#c49a2c").strip(),
        }
        contact_values = {
            "email": request.form.get("contact_email", "").strip()[:180],
            "phone": request.form.get("contact_phone", "").strip()[:60],
            "address": request.form.get("contact_address", "").strip()[:240],
        }
        if contact_values["email"] and not re.fullmatch(r"[^\\s@]+@[^\\s@]+\\.[^\\s@]+", contact_values["email"]):
            flash("Adresse e-mail de contact invalide.", "error")
            return redirect(url_for("manage_brand_identity"))
        if contact_values["phone"] and not re.fullmatch(r"[+0-9() .-]{6,60}", contact_values["phone"]):
            flash("Numéro de téléphone de contact invalide.", "error")
            return redirect(url_for("manage_brand_identity"))
        for key in ("primary_color", "secondary_color"):
            if not re.fullmatch(r"#[0-9a-fA-F]{6}", values[key]):
                flash("Couleur invalide : utilisez le format hexadécimal #RRGGBB.", "error")
                return redirect(url_for("manage_brand_identity"))
        social_keys = ("facebook", "instagram", "youtube", "tiktok", "x", "linkedin", "whatsapp")
        social_values = {social_key: request.form.get("social_" + social_key, "").strip()[:300] for social_key in social_keys}
        for social_key, social_url in social_values.items():
            if social_url and not re.match(r"^https://", social_url, re.I):
                flash("Lien invalide pour " + social_key.capitalize() + " : utilisez une adresse HTTPS complète.", "error")
                return redirect(url_for("manage_brand_identity"))
        for key, value in values.items():
            if not value and key in ("platform_name", "party_name"):
                flash("Le nom de la plateforme et celui du parti sont obligatoires.", "error")
                return redirect(url_for("manage_brand_identity"))
            setting = ApplicationSetting.query.filter_by(key="brand_" + key).first()
            if setting is None:
                db.session.add(ApplicationSetting(key="brand_" + key, value=value))
            else:
                setting.value = value
        for contact_key, contact_value in contact_values.items():
            setting = ApplicationSetting.query.filter_by(key="contact_" + contact_key).first()
            if setting is None:
                db.session.add(ApplicationSetting(key="contact_" + contact_key, value=contact_value))
            else:
                setting.value = contact_value
        for social_key, social_url in social_values.items():
            setting = ApplicationSetting.query.filter_by(key="social_" + social_key).first()
            if setting is None:
                db.session.add(ApplicationSetting(key="social_" + social_key, value=social_url))
            else:
                setting.value = social_url
        for key in keys:
            upload = request.files.get("logo_" + key)
            if not upload or not upload.filename:
                continue
            raw = upload.read(5 * 1024 * 1024 + 1)
            if len(raw) > 5 * 1024 * 1024:
                flash("Chaque logo doit peser 5 Mo maximum.", "error")
                db.session.rollback()
                return redirect(url_for("manage_brand_identity"))
            try:
                image = Image.open(BytesIO(raw))
                detected_format = image.format
                width, height = image.size
                image.verify()
                if detected_format not in ("PNG", "JPEG", "WEBP") or width > 6000 or height > 6000:
                    raise ValueError("Format ou dimensions non autorisés.")
            except Exception:
                flash("Image invalide. Formats acceptés : PNG, JPG et WebP.", "error")
                db.session.rollback()
                return redirect(url_for("manage_brand_identity"))
            detected_mimetype = {"PNG": "image/png", "JPEG": "image/jpeg", "WEBP": "image/webp"}[detected_format]
            asset = BrandAsset.query.filter_by(key=key).first()
            if asset is None:
                asset = BrandAsset(key=key, data=raw, mimetype=detected_mimetype, filename=upload.filename[:180])
                db.session.add(asset)
            else:
                asset.data = raw
                asset.mimetype = detected_mimetype
                asset.filename = upload.filename[:180]
        _audit("modification identité visuelle", "paramètres", None, "Identité visuelle et logos mis à jour")
        db.session.commit()
        flash("Les paramètres de l’identité visuelle ont été enregistrés.", "success")
        return redirect(url_for("manage_brand_identity"))
    assets = {key: BrandAsset.query.filter_by(key=key).first() for key in keys}
    return render_template("branding_admin.html", branding=_brand_values(), assets=assets, social_links={key: (ApplicationSetting.query.filter_by(key="social_" + key).first().value or "").strip() if ApplicationSetting.query.filter_by(key="social_" + key).first() else "" for key in ("facebook", "instagram", "youtube", "tiktok", "x", "linkedin", "whatsapp")})


@app.route("/identite/logo/<key>")
def brand_logo(key):
    if key not in ("primary", "admin", "login"):
        abort(404)
    asset = BrandAsset.query.filter_by(key=key).first()
    if asset:
        # A compact rendition for the loader avoids displaying a partially
        # transferred high-resolution logo on mobile connections.
        if request.args.get("size") == "256":
            try:
                with Image.open(BytesIO(asset.data)) as source:
                    logo = ImageOps.exif_transpose(source).convert("RGBA")
                    logo.thumbnail((256, 256), Image.Resampling.LANCZOS)
                    thumbnail = BytesIO()
                    logo.save(thumbnail, format="WEBP", quality=90, method=4)
                    thumbnail.seek(0)
                return send_file(
                    thumbnail, mimetype="image/webp",
                    etag=hashlib.sha256(asset.data + b":loader-256-v1").hexdigest(),
                    max_age=0, conditional=True,
                )
            except (OSError, ValueError, Image.DecompressionBombError):
                # The original remains available for unsupported asset formats.
                pass
        response = send_file(BytesIO(asset.data), mimetype=asset.mimetype, max_age=0)
        response.headers["Cache-Control"] = "no-store, no-cache, must-revalidate, max-age=0"
        response.headers["Pragma"] = "no-cache"
        return response
    return redirect(url_for("static", filename="puna-logo.jpg"))


@app.get("/puna-icon/<int:size>.png")
def puna_install_icon(size):
    if size not in (180, 192, 512):
        abort(404)
    with Image.open(os.path.join(app.static_folder, "puna-logo.jpg")) as logo:
        icon = ImageOps.pad(logo.convert("RGB"), (size, size), color="#102b67")
        output = BytesIO()
        icon.save(output, "PNG")
        output.seek(0)
    return send_file(output, mimetype="image/png", max_age=86400)


@app.get("/raccourci-puna.url")
def puna_windows_shortcut():
    data = b"[InternetShortcut]\r\nURL=https://punardc.org/\r\n"
    return send_file(BytesIO(data), mimetype="application/octet-stream",
                     as_attachment=True, download_name="PUNA DIGITAL.url")


@app.get("/puna-sw.js")
def puna_service_worker():
    return send_file(os.path.join(app.static_folder, "puna-worker.js"),
                     mimetype="application/javascript", max_age=0)


@app.route("/favicon.ico")
@app.route("/favicon.png")
def public_favicon():
    """Sert l'emblème officiel PUNA fourni pour l'icône du site."""
    response = send_file(
        os.path.join(app.root_path, "static", "puna-official-favicon.jpg"),
        mimetype="image/jpeg",
        max_age=3600,
    )
    response.headers["X-Content-Type-Options"] = "nosniff"
    return response


@app.route("/parametres/tarifs", methods=["GET", "POST"])
@role_required("super_admin","finances")
def manage_tariffs():
    if not _module_access("finances"): abort(403)
    if request.method == "POST":
        updates = {}
        for key in TARIFF_DEFAULTS:
            raw = request.form.get(key, "").strip().replace(",", ".")
            currency = request.form.get(key.replace("_amount", "_currency"), "").strip().upper()
            if key.endswith("_amount"):
                try:
                    amount = Decimal(raw)
                except (InvalidOperation, TypeError):
                    amount = Decimal("-1")
                if not amount.is_finite() or amount <= 0 or amount > Decimal("999999999") or amount != amount.quantize(Decimal("0.01")):
                    flash("Chaque montant doit être un nombre positif valide.", "error")
                    return render_template("tariffs_admin.html", tariffs=_tariff_settings()), 400
                updates[key] = format(amount.normalize(), "f")
            elif currency not in {"USD", "CDF"}:
                flash("Devise non autorisée. Choisissez USD ou CDF.", "error")
                return render_template("tariffs_admin.html", tariffs=_tariff_settings()), 400
            else:
                updates[key] = currency
        for key, value in updates.items():
            setting = ApplicationSetting.query.filter_by(key=key).first()
            if setting is None:
                db.session.add(ApplicationSetting(key=key, value=value))
            else:
                setting.value = value
        _audit("modification tarification","tarification",None,"Mise à jour de la grille tarifaire")
        db.session.commit()
        flash("La grille tarifaire a été enregistrée.", "success")
        return redirect(url_for("manage_tariffs"))
    return render_template("tariffs_admin.html", tariffs=_tariff_settings())




@app.get("/tarifs")
def public_tariffs():
    items = PublicCatalogItem.query.filter_by(published=True).order_by(
        PublicCatalogItem.sort_order, PublicCatalogItem.category, PublicCatalogItem.name,
        PublicCatalogItem.id).all()
    lines, totals, _ = _store_cart()
    return render_template("public_tariffs.html", tariffs=_tariff_settings(), items=items,
        cart_count=sum(line["qty"] for line in lines), categories=sorted({i.category for i in items}),
        store_mode=_store_mode(), **_catalog_context(items))


def _catalog_context(items):
    ids=[item.id for item in items]
    stocks={stock.item_id:stock for stock in CatalogStock.query.filter(CatalogStock.item_id.in_(ids)).all()}
    photos={}
    for photo in db.session.query(CatalogPhoto.id,CatalogPhoto.item_id).filter(CatalogPhoto.item_id.in_(ids)).order_by(CatalogPhoto.sort_order,CatalogPhoto.id):
        photos.setdefault(photo.item_id,[]).append(photo.id)
    variants={v.item_id:v for v in CatalogVariant.query.filter(CatalogVariant.item_id.in_(ids)).all()}
    return {"stocks":stocks,"photos":photos,"variants":variants}


def _catalog_admin_page(status=200):
    items=PublicCatalogItem.query.order_by(PublicCatalogItem.sort_order,PublicCatalogItem.id).all()
    return render_template("public_catalog_admin.html",items=items,**_catalog_context(items),
        alerts=CatalogStockAlert.query.order_by(CatalogStockAlert.id.desc()).limit(30).all(),
        movements=CatalogStockMovement.query.order_by(CatalogStockMovement.id.desc()).limit(50).all(),
        transfers=CatalogTransfer.query.order_by(CatalogTransfer.id.desc()).limit(50).all(),
        transfer_reference=secrets.token_hex(16), item_names={item.id:item.name for item in items}),status


def _catalog_photo_data(upload):
    raw=upload.stream.read(8*1024*1024+1)
    if len(raw)>8*1024*1024: raise ValueError("Photo trop volumineuse (8 Mo maximum).")
    with Image.open(BytesIO(raw),formats=["JPEG","PNG","WEBP"]) as photo:
        if photo.width*photo.height>24000000: raise ValueError("Dimensions trop importantes.")
        photo=ImageOps.exif_transpose(photo).convert("RGB")
        photo.thumbnail((1400,1400))
        buffer=BytesIO()
        photo.save(buffer,format="JPEG",quality=84,optimize=True)
        return buffer.getvalue()


@app.get("/boutique/photo/<int:photo_id>")
def catalog_photo(photo_id):
    photo=db.session.get(CatalogPhoto,photo_id)
    if not photo: abort(404)
    item=db.session.get(PublicCatalogItem,photo.item_id)
    if not item or (not item.published and not (session.get("admin_authenticated") and _module_access("finances"))): abort(404)
    response=send_file(BytesIO(photo.data),mimetype="image/jpeg",max_age=0)
    response.headers["Cache-Control"]="no-store"
    response.headers["X-Content-Type-Options"]="nosniff"
    return response


def _catalog_stock_notice(stock):
    if stock.on_hand>stock.threshold or not stock.alert_email:
        stock.low_alerted=False
        return
    if not stock.low_alerted:
        stock.low_alerted=True
        db.session.add(CatalogStockAlert(item_id=stock.item_id,email=stock.alert_email,
            balance=stock.on_hand,threshold=stock.threshold))


def _catalog_send_alerts(item_ids):
    # Atomic claim prevents concurrent duplicate sends. Failed sends remain visible for manual retry.
    pending=CatalogStockAlert.query.filter(CatalogStockAlert.item_id.in_(item_ids),CatalogStockAlert.state=="pending").all()
    for alert in pending:
        alert_id=alert.id
        claimed=CatalogStockAlert.query.filter_by(id=alert_id,state="pending").update({"state":"sending"},synchronize_session=False)
        db.session.commit()
        if not claimed: continue
        alert=db.session.get(CatalogStockAlert,alert_id)
        item=db.session.get(PublicCatalogItem,alert.item_id)
        variant=db.session.get(CatalogVariant,item.id)
        details=f"\nSKU : {variant.sku}\nDépôt : {variant.depot or 'Non renseigné'}" if variant else ""
        ok=_send_member_email(alert.email,"PUNA DIGITAL - Alerte de stock",
            f"Produit : {item.name}{details}\nStock restant : {alert.balance}\nSeuil : {alert.threshold}\nVeuillez vérifier le réapprovisionnement.",None,None)
        alert.state="sent" if ok else "failed"
        db.session.commit()


def _catalog_transfer(source_id,destination_id,quantity,reference,note=""):
    # Lock in ascending item order, then stock rows in the same order. Do not move reserved units.
    if (not source_id or not destination_id or source_id==destination_id or quantity is None
            or not 1<=quantity<=10000000 or not re.fullmatch(r"[a-f0-9]{32}",reference or "") or len(note)>200):
        raise ValueError("Vérifiez les deux dépôts, la quantité et la référence.")
    ids=sorted((source_id,destination_id))
    items={item.id:item for item in PublicCatalogItem.query.filter(PublicCatalogItem.id.in_(ids))
        .order_by(PublicCatalogItem.id).with_for_update().populate_existing().all()}
    previous=CatalogTransfer.query.filter_by(reference=reference).first()
    if previous:
        if (previous.source_id,previous.destination_id,previous.quantity,previous.note)!=(source_id,destination_id,quantity,note):
            raise ValueError("La référence de ce transfert est déjà utilisée.")
        return None
    variants={v.item_id:v for v in CatalogVariant.query.filter(CatalogVariant.item_id.in_(ids)).all()}
    stocks={s.item_id:s for s in CatalogStock.query.filter(CatalogStock.item_id.in_(ids))
        .order_by(CatalogStock.item_id).with_for_update().populate_existing().all()}
    if len(items)!=2 or len(variants)!=2 or len(stocks)!=2:
        raise ValueError("Créez d’abord les fiches SKU et stocks des deux dépôts.")
    source=items[source_id]; target=items[destination_id]
    sv=variants[source_id]; tv=variants[destination_id]
    norm=lambda value: " ".join((value or "").casefold().split())
    if (not norm(sv.depot) or not norm(tv.depot) or norm(sv.depot)==norm(tv.depot)
            or tuple(map(norm,(source.name,source.category,sv.size,sv.color)))!=tuple(map(norm,(target.name,target.category,tv.size,tv.color)))):
        raise ValueError("Le transfert exige le même produit, la même taille et la même couleur dans deux dépôts différents.")
    out=stocks[source_id]; incoming=stocks[destination_id]
    if out.on_hand-out.reserved<quantity:
        raise ValueError("Stock libre insuffisant : les unités réservées ne peuvent pas être transférées.")
    if incoming.on_hand+quantity>10000000:
        raise ValueError("Le stock maximum du dépôt destinataire serait dépassé.")
    out.on_hand-=quantity
    incoming.on_hand+=quantity
    db.session.add(CatalogTransfer(reference=reference,source_id=source_id,destination_id=destination_id,quantity=quantity,
        note=note,actor=session.get("admin_username","admin")[:120]))
    reason="Transfert "+reference
    db.session.add_all([CatalogStockMovement(item_id=source_id,delta=-quantity,balance=out.on_hand,reason=reason),
        CatalogStockMovement(item_id=destination_id,delta=quantity,balance=incoming.on_hand,reason=reason)])
    _catalog_stock_notice(out)
    _catalog_stock_notice(incoming)
    _audit("transfert stock","catalogue",source_id,f"{reference}: {quantity} unités vers #{destination_id}. {note}")
    return ids


def _catalog_reserve(order,lines):
    for line in sorted(lines,key=lambda line:line["id"]):
        item=PublicCatalogItem.query.filter_by(id=line["id"]).with_for_update().populate_existing().first()
        if not item or not item.published or not item.available or str(item.amount)!=line["price"] or item.currency!=line["currency"]:
            raise ValueError("Le catalogue a changé.")
        stock=CatalogStock.query.filter_by(item_id=item.id).with_for_update().populate_existing().first()
        if not stock or stock.on_hand-stock.reserved<line["qty"]:
            raise ValueError("Quantité indisponible.")
        stock.reserved+=line["qty"]
        db.session.add(CatalogReservation(order_id=order.id,item_id=item.id,quantity=line["qty"]))


def _catalog_finalize(order,paid):
    affected=[]
    holds=CatalogReservation.query.filter_by(order_id=order.id,state="held").order_by(CatalogReservation.item_id).all()
    for hold in holds:
        stock=CatalogStock.query.filter_by(item_id=hold.item_id).with_for_update().populate_existing().one()
        if stock.reserved<hold.quantity or (paid and stock.on_hand<hold.quantity):
            raise ValueError("Réservation incohérente.")
        stock.reserved-=hold.quantity
        if paid:
            stock.on_hand-=hold.quantity
            db.session.add(CatalogStockMovement(item_id=stock.item_id,delta=-hold.quantity,balance=stock.on_hand,reason=order.reference))
            _catalog_stock_notice(stock)
            affected.append(stock.item_id)
        hold.state="sold" if paid else "released"
    return affected


def _store_mode():
    if not _malipo_enabled():
        return "off"
    if _malipo_is_sandbox():
        if session.get("admin_authenticated") and _module_access("finances"):
            return "sandbox"
        return "off"
    return "live" if os.getenv("MALIPO_STORE_LIVE_ENABLED","0")=="1" else "off"


def _store_cart():
    cart = session.get("store_cart", {})
    lines, totals, removed = [], {}, False
    for key, qty in list(cart.items())[:30]:
        if not str(key).isdigit() or type(qty) is not int or not 1 <= qty <= 20:
            removed = True
            continue
        item = db.session.get(PublicCatalogItem,int(key))
        if not item or not item.published or not item.available:
            removed = True
            continue
        stock=db.session.get(CatalogStock,item.id)
        if stock and stock.on_hand-stock.reserved<qty:
            removed=True
            continue
        total = item.amount * qty
        variant=db.session.get(CatalogVariant,item.id)
        label=item.name
        if variant:
            details=" / ".join(filter(None,[variant.size,variant.color,variant.depot]))
            if details: label+=f" ({details})"
        lines.append({"id":item.id,"name":label,"category":item.category,"qty":qty,
            "price":str(item.amount),"currency":item.currency,"total":str(total)})
        totals[item.currency] = totals.get(item.currency,Decimal("0")) + total
    return lines, totals, removed


def _store_quote(lines):
    return hashlib.sha256(json.dumps(lines,sort_keys=True,ensure_ascii=False).encode()).hexdigest()


@app.post("/boutique/panier")
def store_cart_change():
    cart = dict(session.get("store_cart",{}))
    item_id = request.form.get("item_id",type=int)
    action = request.form.get("action","add")
    if not item_id or action not in {"add","set","remove","buy"}: abort(400)
    key = str(item_id)
    qty = request.form.get("qty",1,type=int)
    if action=="remove" or (action=="set" and qty==0):
        cart.pop(key,None)
    else:
        item = db.session.get(PublicCatalogItem,item_id)
        if not item or not item.published or not item.available: abort(404)
        if not 1<=qty<=20: abort(400)
        if key not in cart and len(cart)>=30: abort(400)
        desired=min(20,cart.get(key,0)+qty) if action=="add" else qty
        stock=db.session.get(CatalogStock,item_id)
        if stock and desired>stock.on_hand-stock.reserved:
            flash("Quantité indisponible.","warning")
            return redirect(url_for("store_cart_view"))
        cart[key]=desired
    session["store_cart"]=cart
    if action=="add":
        flash("Article ajouté au panier.","success")
        return redirect(url_for("public_tariffs")+"#articles")
    return redirect(url_for("store_checkout" if action=="buy" else "store_cart_view"))


@app.get("/panier")
def store_cart_view():
    lines, totals, removed = _store_cart()
    if removed:
        session["store_cart"]={str(line["id"]):line["qty"] for line in lines}
        flash("Les articles indisponibles ont été retirés du panier.","warning")
    response=app.make_response(render_template("store_cart.html",lines=lines,totals=totals,store_mode=_store_mode(), **_catalog_context([db.session.get(PublicCatalogItem,line["id"]) for line in lines])))
    response.headers["Cache-Control"]="no-store, private"
    return response


@app.route("/commande/checkout",methods=["GET","POST"])
def store_checkout():
    mode=_store_mode()
    lines,totals,removed=_store_cart()
    supported=(len(totals)==1 and "USD" in totals and totals["USD"]==totals["USD"].to_integral_value()
        and 0<totals["USD"]<=1000000)
    if request.method=="GET":
        session["store_checkout_key"]=secrets.token_urlsafe(32)
        response=app.make_response(render_template("store_checkout.html",lines=lines,totals=totals,store_mode=mode,
            supported=supported and not removed,quote=_store_quote(lines),checkout_key=session["store_checkout_key"]))
        response.headers["Cache-Control"]="no-store, private"
        return response
    key=request.form.get("checkout_key","")
    if not key or key!=session.get("store_checkout_key"): abort(409)
    existing=StoreOrder.query.filter_by(checkout_key=key).first()
    if existing:
        return redirect(url_for("store_order_status",token=existing.token))
    if mode=="off" or not supported or removed or request.form.get("quote")!=_store_quote(lines):
        flash("Le paiement n’est pas disponible ou le panier a changé. Vérifiez votre commande.","warning")
        return redirect(url_for("store_cart_view"))
    name=request.form.get("customer_name","").strip()
    email=request.form.get("email","").strip()
    phone=request.form.get("phone","").strip().replace(" ","")
    network=request.form.get("network","")
    if (not 1<=len(name)<=120 or len(email)>180 or not re.fullmatch(r"[^\s@]+@[^\s@]+\.[^\s@]+",email)
            or not re.fullmatch(r"\+243\d{9}",phone)
            or network not in {"VODACOM_MPESA","AIRTEL_MONEY","ORANGE_MONEY"}
            or request.form.get("accept")!="1"):
        flash("Vérifiez vos coordonnées et confirmez la commande.","error")
        return redirect(url_for("store_checkout"))
    order=StoreOrder(reference="CMD-"+secrets.token_hex(8).upper(),token=secrets.token_urlsafe(32),
        checkout_key=key,lines_json=json.dumps(lines,ensure_ascii=False),amount=totals["USD"],currency="USD",
        customer_name=name,email=email,phone=phone,network=network,mode=mode)
    db.session.add(order)
    from sqlalchemy.exc import IntegrityError
    try:
        db.session.flush()
        if mode=="live": _catalog_reserve(order,lines)
        db.session.commit()
    except ValueError:
        db.session.rollback()
        flash("Stock insuffisant ou article modifié. Vérifiez votre panier.","warning")
        return redirect(url_for("store_cart_view"))
    except IntegrityError:
        db.session.rollback()
        existing=StoreOrder.query.filter_by(checkout_key=key).first()
        if existing: return redirect(url_for("store_order_status",token=existing.token))
        raise
    session.pop("store_cart",None)
    try:
        callback=os.getenv("MALIPO_WEBHOOK_URL","").strip() or url_for("malipo_webhook",_external=True,_scheme="https")
        charge=_malipo_api_request("POST","/charges",{"amount":int(order.amount),"currency":"USD",
            "phone":order.phone,"network":order.network,"description":"PUNA - Commande "+order.reference,
            "metadata":{"puna_order_reference":order.reference},"callback_url":callback},order.checkout_key)
        charge_id=charge.get("id")
        if not isinstance(charge_id,str) or not 0<len(charge_id)<=120: raise ValueError("Référence invalide")
        order.charge_id=charge_id
        order.status="pending"
        db.session.commit()
    except Exception:
        db.session.rollback()
        app.logger.exception("Initialisation commande Malipo non confirmée")
    return redirect(url_for("store_order_status",token=order.token))


def _store_apply_charge(order,charge):
    mode="sandbox" if _malipo_is_sandbox() else "live"
    if order.mode!=mode or not isinstance(charge,dict) or charge.get("id")!=order.charge_id:
        raise ValueError("Transaction ou environnement incohérent")
    if type(charge.get("amount")) is not int or charge["amount"]!=int(order.amount) or charge.get("currency")!=order.currency:
        raise ValueError("Montant ou devise incohérent")
    order=StoreOrder.query.filter_by(id=order.id).with_for_update().populate_existing().one()
    if order.status in {"paid","failed"}: return
    affected=[]
    status=str(charge.get("status","")).lower()
    if status in {"succeeded","paid","completed"}:
        order.status="paid"
        if order.mode=="live":
            affected=_catalog_finalize(order,True)
            ref="VENTE-"+order.reference
            if not FinanceEntry.query.filter_by(reference=ref).first():
                db.session.add(FinanceEntry(entry_type="income",category="Vente articles",description="Commande "+order.reference,
                    amount=order.amount,currency=order.currency,reference=ref,payment_method=order.network))
    elif status in {"failed","declined","expired","cancelled","canceled"}:
        if order.mode=="live": _catalog_finalize(order,False)
        order.status="failed"
    else: order.status="pending"
    db.session.commit()
    if affected: _catalog_send_alerts(affected)


@app.get("/commande/<token>")
def store_order_status(token):
    order=StoreOrder.query.filter_by(token=token).first_or_404()
    if request.args.get("refresh")=="1" and order.charge_id and _malipo_enabled() and order.status!="paid":
        try:
            charge=_malipo_api_request("GET","/charges/"+order.charge_id)
            _store_apply_charge(order,charge)
        except Exception:
            db.session.rollback()
            flash("Vérification momentanément indisponible.","warning")
    response=app.make_response(render_template("store_order.html",order=order,lines=json.loads(order.lines_json)))
    response.headers["Cache-Control"]="no-store, private"
    response.headers["Referrer-Policy"]="no-referrer"
    return response


@app.get("/commande/<token>/recu")
def store_order_receipt(token):
    order=StoreOrder.query.filter_by(token=token,status="paid",mode="live").first_or_404()
    rows=[("Référence",order.reference),("Client",order.customer_name),("Montant",f"{order.amount} {order.currency}"),
        ("Transaction",order.charge_id),("Canal",order.network)]
    rows.extend((line["name"],f'{line["qty"]} × {line["price"]} {line["currency"]}') for line in json.loads(order.lines_json))
    response=send_file(BytesIO(_pdf_document("REÇU DE VENTE - PAIEMENT CONFIRMÉ",rows)),mimetype="application/pdf",
        as_attachment=True,download_name=order.reference+".pdf")
    response.headers["Cache-Control"]="no-store, private"
    return response


@app.get("/finances/commandes")
@role_required("super_admin","finances")
def store_orders_admin():
    if not _module_access("finances"): abort(403)
    orders=StoreOrder.query.order_by(StoreOrder.created_at.desc()).limit(300).all()
    return render_template("store_orders_admin.html",orders=orders)


@app.route("/parametres/catalogue", methods=["GET","POST"])
@role_required("super_admin","finances")
def manage_public_catalog():
    if not _module_access("finances"): abort(403)
    if request.method == "POST":
        action = request.form.get("action","save")
        if action=="transfer":
            from sqlalchemy.exc import IntegrityError
            try:
                affected=_catalog_transfer(request.form.get("source_id",type=int),request.form.get("destination_id",type=int),
                    request.form.get("quantity",type=int),request.form.get("transfer_reference",""),request.form.get("note","").strip())
                db.session.commit()
            except (ValueError,IntegrityError) as exc:
                db.session.rollback()
                flash(str(exc) if isinstance(exc,ValueError) else "Transfert déjà enregistré ou conflit. Vérifiez l’historique.","error")
                return _catalog_admin_page(400)
            if affected: _catalog_send_alerts(affected)
            flash("Transfert enregistré." if affected else "Ce transfert a déjà été enregistré.","success")
            return redirect(url_for("manage_public_catalog"))
        item_id = request.form.get("item_id", type=int)
        item = PublicCatalogItem.query.filter_by(id=item_id).with_for_update().populate_existing().first() if item_id is not None else None
        if item_id is not None and item is None: abort(404)
        if action=="retry_alert":
            alert=CatalogStockAlert.query.filter(CatalogStockAlert.id==request.form.get("alert_id",type=int),
                CatalogStockAlert.state.in_(["pending","failed"])).with_for_update().first_or_404()
            alert.state="pending"
            db.session.commit()
            _catalog_send_alerts([alert.item_id])
            return redirect(url_for("manage_public_catalog"))
        if action in {"photo_delete","photo_primary"}:
            if not item: abort(400)
            photo=CatalogPhoto.query.filter_by(id=request.form.get("photo_id",type=int),item_id=item.id).first_or_404()
            if action=="photo_delete": db.session.delete(photo)
            else:
                for index,row in enumerate(CatalogPhoto.query.filter_by(item_id=item.id).order_by(CatalogPhoto.sort_order,CatalogPhoto.id)):
                    row.sort_order=0 if row.id==photo.id else index+1
            db.session.commit()
            return redirect(url_for("manage_public_catalog"))
        if action == "archive":
            if item is None: abort(400)
            item.published = False
            _audit("archivage article","catalogue",item.id,item.name)
        elif action == "save":
            name = request.form.get("name","").strip()
            category = request.form.get("category","").strip()
            description = request.form.get("description","").strip()
            currency = request.form.get("currency","").strip().upper()
            order = request.form.get("sort_order",0,type=int)
            try:
                amount = Decimal(request.form.get("amount","").strip().replace(",","."))
                valid_amount = (amount.is_finite() and 0 < amount <= Decimal("999999999")
                    and amount == amount.quantize(Decimal("0.01")))
            except (InvalidOperation, ValueError):
                valid_amount = False
            if not (0 < len(name) <= 120 and 0 < len(category) <= 80 and len(description) <= 500
                    and currency in {"USD","CDF"} and valid_amount and 0 <= order <= 100000):
                flash("Vérifiez le nom, la catégorie, la devise et le montant de l’article.","error")
                return _catalog_admin_page(400)
            if item is None:
                item = PublicCatalogItem()
                db.session.add(item)
            item.name, item.category, item.description = name, category, description
            item.amount, item.currency, item.sort_order = amount, currency, order
            item.published = request.form.get("published") == "1"
            item.available = request.form.get("available") == "1"
            db.session.flush()
            stock=CatalogStock.query.filter_by(item_id=item.id).with_for_update().populate_existing().first()
            if "stock_quantity" in request.form:
                quantity=request.form.get("stock_quantity",type=int)
                threshold=request.form.get("stock_threshold",type=int)
                email=request.form.get("stock_email","").strip()
                if (quantity is None or threshold is None or not 0<=quantity<=10000000 or not 0<=threshold<=10000000
                        or (email and (len(email)>180 or not re.fullmatch(r"[^\s@]+@[^\s@]+\.[^\s@]+",email)))
                        or (stock and quantity<stock.reserved)):
                    db.session.rollback()
                    flash("Stock, seuil ou e-mail invalide. Le stock doit couvrir les réservations.","error")
                    return _catalog_admin_page(400)
                if not stock:
                    stock=CatalogStock(item_id=item.id,on_hand=0,reserved=0,threshold=0,alert_email="",low_alerted=False)
                    db.session.add(stock)
                delta=quantity-stock.on_hand
                if delta: db.session.add(CatalogStockMovement(item_id=item.id,delta=delta,balance=quantity,reason="Ajustement administratif"))
                if stock.alert_email!=email or stock.threshold!=threshold: stock.low_alerted=False
                stock.on_hand,stock.threshold,stock.alert_email=quantity,threshold,email
                _catalog_stock_notice(stock)
            if "sku" in request.form:
                sku=request.form.get("sku","").strip().upper() or f"ART-{item.id}"
                size=request.form.get("size","").strip()
                color=request.form.get("color","").strip()
                depot=request.form.get("depot","").strip()
                duplicate=CatalogVariant.query.filter(CatalogVariant.sku==sku,CatalogVariant.item_id!=item.id).first()
                if (not re.fullmatch(r"[A-Z0-9][A-Z0-9._-]{0,79}",sku) or len(size)>40 or len(color)>60 or len(depot)>120 or duplicate):
                    db.session.rollback()
                    flash("Référence article unique, taille, couleur ou dépôt invalide.","error")
                    return _catalog_admin_page(400)
                variant=db.session.get(CatalogVariant,item.id)
                if not variant:
                    variant=CatalogVariant(item_id=item.id,sku=sku)
                    db.session.add(variant)
                variant.sku,variant.size,variant.color,variant.depot=sku,size,color,depot
            uploads=[upload for upload in request.files.getlist("photos") if upload.filename]
            if uploads:
                count=CatalogPhoto.query.filter_by(item_id=item.id).count()
                try:
                    if count+len(uploads)>6: raise ValueError("Six photos maximum par article.")
                    for index,upload in enumerate(uploads):
                        db.session.add(CatalogPhoto(item_id=item.id,data=_catalog_photo_data(upload),sort_order=count+index))
                except (ValueError,OSError,Image.DecompressionBombError):
                    db.session.rollback()
                    flash("Photo invalide : JPEG, PNG ou WebP, 8 Mo maximum, six photos par article.","error")
                    return _catalog_admin_page(400)
            _audit("enregistrement article","catalogue",item.id,item.name)
        else:
            abort(400)
        db.session.commit()
        if action=="save": _catalog_send_alerts([item.id])
        flash("Catalogue enregistré.","success")
        return redirect(url_for("manage_public_catalog"))
    return _catalog_admin_page()


def _email_api_is_configured():
    return all(os.environ.get(key, "").strip() for key in ("BREVO_API_KEY", "BREVO_SENDER_EMAIL"))


def _campaign_email_valid(address):
    return bool(address and re.fullmatch(r"[^\s@]+@[^\s@]+\.[^\s@]+", address.strip()))


def _campaign_render(template, recipient):
    values = {"first_name": recipient.first_name or "", "last_name": recipient.last_name or "",
              "member_number": recipient.member_number or "", "reference": recipient.member_reference or ""}
    return re.sub(r"\{(first_name|last_name|member_number|reference)\}",
                  lambda match: values[match.group(1)], template)


def _campaign_prepare_recipients(campaign):
    if campaign.status != "draft":
        return False
    query = MembershipApplication.query.filter(
        MembershipApplication.status == "approved",
        MembershipApplication.consent.is_(True),
        MembershipApplication.email.isnot(None), MembershipApplication.email != "")
    if campaign.province:
        query = query.filter(MembershipApplication.province == campaign.province)
    members = query.order_by(MembershipApplication.id.asc()).all()
    seen = set()
    for member in members:
        address = (member.email or "").strip().lower()
        if not _campaign_email_valid(address) or address in seen:
            continue
        seen.add(address)
        db.session.add(EmailCampaignRecipient(
            campaign_id=campaign.id, member_reference=member.reference, email=address,
            first_name=member.first_name or "", last_name=member.last_name or "",
            member_number=member.member_number, status="pending"))
    campaign.total_recipients = len(seen)
    campaign.status = "sending" if seen else "sent"
    if not seen:
        campaign.sent_at = datetime.now(timezone.utc)
    db.session.commit()
    return True


def _campaign_send_batch(campaign, batch_size=10):
    if campaign.status not in {"sending", "partial"}:
        return {"sent": 0, "failed": 0, "pending": 0}
    recipients = (EmailCampaignRecipient.query.filter_by(campaign_id=campaign.id, status="pending")
                  .order_by(EmailCampaignRecipient.id.asc()).limit(batch_size).all())
    sent_now = failed_now = 0
    for recipient in recipients:
        subject = _campaign_render(campaign.subject, recipient)[:200]
        body = _campaign_render(campaign.body, recipient)
        ok = _send_member_email(recipient.email, subject, body, None, None)
        if ok:
            recipient.status = "sent"
            recipient.sent_at = datetime.now(timezone.utc)
            recipient.error_message = None
            sent_now += 1
        else:
            recipient.status = "failed"
            recipient.error_message = "Échec API Brevo : vérifier la clé, l’expéditeur et les journaux Railway."
            failed_now += 1
        db.session.commit()
    pending = EmailCampaignRecipient.query.filter_by(campaign_id=campaign.id, status="pending").count()
    campaign.sent_count = EmailCampaignRecipient.query.filter_by(campaign_id=campaign.id, status="sent").count()
    campaign.failed_count = EmailCampaignRecipient.query.filter_by(campaign_id=campaign.id, status="failed").count()
    if pending == 0:
        campaign.status = "sent" if campaign.failed_count == 0 else "partial"
        campaign.sent_at = datetime.now(timezone.utc)
    else:
        campaign.status = "sending"
    db.session.commit()
    return {"sent": sent_now, "failed": failed_now, "pending": pending}



def _broadcast_members(campaign):
    query = MembershipApplication.query.filter(
        MembershipApplication.status == "approved",
        MembershipApplication.consent.is_(True))
    value = (campaign.target_value or "").strip()
    if campaign.target_type == "province" and value:
        query = query.filter(MembershipApplication.province == value)
    elif campaign.target_type == "commune" and value:
        query = query.filter(MembershipApplication.current_commune == value)
    elif campaign.target_type == "federation" and value:
        query = query.filter(MembershipApplication.federation == value)
    elif campaign.target_type == "structure" and value:
        try:
            root_id = int(value)
        except ValueError:
            return []
        units = OrganizationalUnit.query.filter_by(active=True).all()
        children = {}
        for unit in units:
            children.setdefault(unit.parent_id, []).append(unit.id)
        unit_ids, stack = set(), [root_id]
        while stack:
            current = stack.pop()
            if current in unit_ids:
                continue
            unit_ids.add(current)
            stack.extend(children.get(current, []))
        member_ids = [row[0] for row in db.session.query(PartyOfficial.member_id).filter(
            PartyOfficial.active.is_(True), PartyOfficial.unit_id.in_(unit_ids),
            PartyOfficial.member_id.isnot(None)).distinct().all()]
        if not member_ids:
            return []
        query = query.filter(MembershipApplication.id.in_(member_ids))
    return query.order_by(MembershipApplication.id.asc()).all()


def _broadcast_destination(member, channel):
    if channel == "email":
        value = (member.email or "").strip().lower()
        return value if _campaign_email_valid(value) else ""
    if channel in ("sms", "whatsapp"):
        return member.phone if _brevo_phone_number(member.phone) else ""
    return ""


def _broadcast_preview(campaign):
    members = _broadcast_members(campaign)
    counts = {channel: 0 for channel in (campaign.channels or "").split(",") if channel}
    seen = {channel: set() for channel in counts}
    for member in members:
        for channel in counts:
            destination = _broadcast_destination(member, channel)
            normalized = destination.lower() if channel == "email" else _brevo_phone_number(destination)
            if normalized and normalized not in seen[channel]:
                seen[channel].add(normalized)
                counts[channel] += 1
    return len(members), counts


def _broadcast_prepare(campaign):
    if campaign.status != "draft":
        return False
    members = _broadcast_members(campaign)
    channels = [c for c in (campaign.channels or "").split(",") if c in ("email", "sms", "whatsapp")]
    added = 0
    for channel in channels:
        seen = set()
        for member in members:
            destination = _broadcast_destination(member, channel)
            normalized = destination.lower() if channel == "email" else _brevo_phone_number(destination)
            if not normalized or normalized in seen:
                continue
            seen.add(normalized)
            db.session.add(BroadcastRecipient(campaign_id=campaign.id,
                member_reference=member.reference, channel=channel, destination=destination,
                first_name=member.first_name or "", last_name=member.last_name or "",
                member_number=member.member_number, status="pending"))
            added += 1
    campaign.total_recipients = added
    campaign.status = "sending" if added else "sent"
    if not added:
        campaign.completed_at = datetime.now(timezone.utc)
    db.session.commit()
    return True


def _broadcast_send_batch(campaign, batch_size=10):
    if campaign.status != "sending":
        return {"sent": 0, "failed": 0, "pending": 0}
    rows = BroadcastRecipient.query.filter_by(campaign_id=campaign.id, status="pending").order_by(
        BroadcastRecipient.id.asc()).limit(batch_size).all()
    sent_now = failed_now = 0
    for row in rows:
        member = MembershipApplication.query.filter_by(reference=row.member_reference, status="approved",
            consent=True).first()
        if not member:
            ok, detail = False, "Membre non éligible ou consentement absent."
        else:
            subject = _campaign_render(campaign.subject, row)[:200]
            message = _campaign_render(campaign.body, row)
            if row.channel == "email":
                ok = _send_member_email(row.destination, subject, message, None, None)
                detail = None if ok else "Échec e-mail Brevo."
            elif row.channel == "sms":
                ok, detail = _send_member_sms(row.destination, message)
            else:
                ok, detail = _send_member_whatsapp(row.destination, {"subject": subject[:120], "message": message[:900]})
        row.status = "sent" if ok else "failed"
        row.sent_at = datetime.now(timezone.utc) if ok else None
        row.error_message = None if ok else str(detail or "Envoi refusé")[:300]
        db.session.add(NotificationDelivery(member_reference=row.member_reference, channel=row.channel,
            status="accepted" if ok else "failed", error_message=None if ok else row.error_message))
        db.session.commit()
        sent_now += int(bool(ok))
        failed_now += int(not ok)
    pending = BroadcastRecipient.query.filter_by(campaign_id=campaign.id, status="pending").count()
    campaign.sent_count = BroadcastRecipient.query.filter_by(campaign_id=campaign.id, status="sent").count()
    campaign.failed_count = BroadcastRecipient.query.filter_by(campaign_id=campaign.id, status="failed").count()
    if pending == 0:
        campaign.status = "completed" if campaign.failed_count == 0 else "partial"
        campaign.completed_at = datetime.now(timezone.utc)
    db.session.commit()
    return {"sent": sent_now, "failed": failed_now, "pending": pending}


@app.route("/diffusion", methods=["GET", "POST"])
@role_required("super_admin", "communication", "secretariat")
def manage_broadcasts():
    scope=_admin_scope_record()
    if scope and scope.scope_type!="national": abort(403)  # Diffusion transversale : accès national uniquement.
    if request.method == "POST":
        title = request.form.get("title", "").strip()[:160]
        subject = request.form.get("subject", "").strip()[:200]
        body = request.form.get("body", "").strip()
        target_type = request.form.get("target_type", "all")
        target_value = request.form.get("target_value", "").strip()[:180] or None
        channels = sorted(set(request.form.getlist("channels")) & {"email", "sms", "whatsapp"})
        if not title or not subject or not body or len(body) > 12000 or not channels:
            flash("Complétez le titre, l’objet, le message et choisissez au moins un canal.", "error")
        elif target_type not in {"all", "province", "commune", "federation", "structure"}:
            flash("Cible de diffusion invalide.", "error")
        elif target_type != "all" and not target_value:
            flash("Sélectionnez une valeur pour cette cible.", "error")
        else:
            campaign = BroadcastCampaign(title=title, subject=subject, body=body,
                target_type=target_type, target_value=target_value, channels=",".join(channels), status="draft")
            db.session.add(campaign)
            db.session.commit()
            _audit("création brouillon diffusion", "communications", campaign.id, title)
            db.session.commit()
            return redirect(url_for("broadcast_detail", campaign_id=campaign.id))
    provinces = [r[0] for r in db.session.query(MembershipApplication.province).filter(
        MembershipApplication.province.isnot(None), MembershipApplication.province != "").distinct().order_by(
        MembershipApplication.province).all()]
    communes = [r[0] for r in db.session.query(MembershipApplication.current_commune).filter(
        MembershipApplication.current_commune.isnot(None), MembershipApplication.current_commune != "").distinct().order_by(
        MembershipApplication.current_commune).all()]
    federations = [r[0] for r in db.session.query(MembershipApplication.federation).filter(
        MembershipApplication.federation.isnot(None), MembershipApplication.federation != "").distinct().order_by(
        MembershipApplication.federation).all()]
    structures = OrganizationalUnit.query.filter_by(active=True).order_by(OrganizationalUnit.level, OrganizationalUnit.name).all()
    campaigns = BroadcastCampaign.query.order_by(BroadcastCampaign.created_at.desc()).limit(50).all()
    return render_template("broadcasts.html", provinces=provinces, communes=communes,
        federations=federations, structures=structures, campaigns=campaigns)


@app.route("/diffusion/<int:campaign_id>")
@role_required("super_admin", "communication", "secretariat")
def broadcast_detail(campaign_id):
    scope=_admin_scope_record()
    if scope and scope.scope_type!="national": abort(403)  # Diffusion transversale : accès national uniquement.
    campaign = db.get_or_404(BroadcastCampaign, campaign_id)
    total, channel_counts = _broadcast_preview(campaign) if campaign.status == "draft" else (0, {})
    recipients = BroadcastRecipient.query.filter_by(campaign_id=campaign.id).order_by(
        BroadcastRecipient.id.desc()).limit(100).all()
    pending = BroadcastRecipient.query.filter_by(campaign_id=campaign.id, status="pending").count()
    return render_template("broadcast_detail.html", campaign=campaign, preview_total=total,
        channel_counts=channel_counts, recipients=recipients, pending_count=pending)


@app.route("/diffusion/<int:campaign_id>/envoyer", methods=["POST"])
@role_required("super_admin", "communication", "secretariat")
def broadcast_send(campaign_id):
    scope=_admin_scope_record()
    if scope and scope.scope_type!="national": abort(403)  # Diffusion transversale : accès national uniquement.
    campaign = db.get_or_404(BroadcastCampaign, campaign_id)
    if campaign.status == "draft":
        if request.form.get("confirm_send") != "yes":
            flash("Confirmez explicitement la diffusion.", "error")
            return redirect(url_for("broadcast_detail", campaign_id=campaign.id))
        _broadcast_prepare(campaign)
    if campaign.status == "sending":
        result = _broadcast_send_batch(campaign, 10)
        flash(f"Lot traité : {result['sent']} accepté(s), {result['failed']} échec(s), {result['pending']} restant(s).", 
              "success" if result["failed"] == 0 else "error")
    else:
        flash("Cette diffusion ne peut plus être lancée dans son état actuel.", "error")
    return redirect(url_for("broadcast_detail", campaign_id=campaign.id))


@app.route("/campagnes-mail", methods=["GET", "POST"])
@role_required("super_admin","communication","secretariat")
def manage_email_campaigns():
    scope=_admin_scope_record()
    if scope and scope.scope_type!="national": abort(403)  # Diffusion transversale : accès national uniquement.
    if request.method == "POST":
        title = request.form.get("title", "").strip()[:160]
        subject = request.form.get("subject", "").strip()[:200]
        body = request.form.get("body", "").strip()
        province = request.form.get("province", "").strip()[:100] or None
        if not title or not subject or not body:
            flash("Le titre, l’objet et le message sont obligatoires.", "error")
        elif len(body) > 12000:
            flash("Le message dépasse la taille autorisée de 12 000 caractères.", "error")
        else:
            campaign = EmailCampaign(title=title, subject=subject, body=body, target_group="approved",
                                     province=province, status="draft")
            db.session.add(campaign)
            db.session.commit()
            flash("Brouillon créé. Aucun e-mail n’a encore été envoyé.", "success")
            return redirect(url_for("email_campaign_detail", campaign_id=campaign.id))
    campaigns = EmailCampaign.query.order_by(EmailCampaign.created_at.desc()).limit(100).all()
    provinces = [row[0] for row in db.session.query(MembershipApplication.province).filter(
        MembershipApplication.province.isnot(None), MembershipApplication.province != ""
    ).distinct().order_by(MembershipApplication.province).all()]
    return render_template("email_campaigns.html", campaigns=campaigns, provinces=provinces)


@app.route("/campagnes-mail/<int:campaign_id>")
@role_required("super_admin","communication","secretariat")
def email_campaign_detail(campaign_id):
    scope=_admin_scope_record()
    if scope and scope.scope_type!="national": abort(403)  # Diffusion transversale : accès national uniquement.
    campaign = db.get_or_404(EmailCampaign, campaign_id)
    recipients = EmailCampaignRecipient.query.filter_by(campaign_id=campaign.id).order_by(
        EmailCampaignRecipient.id.desc()).limit(100).all()
    pending_count = EmailCampaignRecipient.query.filter_by(campaign_id=campaign.id, status="pending").count()
    return render_template("email_campaign_detail.html", campaign=campaign, recipients=recipients,
                           pending_count=pending_count)


@app.route("/campagnes-mail/<int:campaign_id>/test", methods=["POST"])
@role_required("super_admin","communication","secretariat")
def email_campaign_test(campaign_id):
    scope=_admin_scope_record()
    if scope and scope.scope_type!="national": abort(403)  # Diffusion transversale : accès national uniquement.
    campaign = db.get_or_404(EmailCampaign, campaign_id)
    address = request.form.get("test_email", "").strip().lower()
    if not _campaign_email_valid(address):
        flash("Saisissez une adresse e-mail valide pour le test.", "error")
    elif not _email_api_is_configured():
        flash("L’API Brevo n’est pas configurée. Ajoutez BREVO_API_KEY et BREVO_SENDER_EMAIL dans les variables Railway.", "error")
    else:
        class TestRecipient:
            first_name, last_name, member_number, member_reference = "Test", "PUNA", "TEST", "TEST"
        subject = _campaign_render(campaign.subject, TestRecipient())[:200]
        body = _campaign_render(campaign.body, TestRecipient())
        if _send_member_email(address, "[TEST] " + subject, body, None, None):
            flash("E-mail de test envoyé.", "success")
        else:
            flash("Échec de l’envoi via Brevo. Vérifiez BREVO_API_KEY, BREVO_SENDER_EMAIL et les journaux Railway pour connaître le motif précis du refus.", "error")
    return redirect(url_for("email_campaign_detail", campaign_id=campaign.id))


@app.route("/campagnes-mail/<int:campaign_id>/envoyer", methods=["POST"])
@role_required("super_admin","communication","secretariat")
def email_campaign_send(campaign_id):
    scope=_admin_scope_record()
    if scope and scope.scope_type!="national": abort(403)  # Diffusion transversale : accès national uniquement.
    campaign = db.get_or_404(EmailCampaign, campaign_id)
    if not _email_api_is_configured():
        flash("L’API Brevo n’est pas configurée. Ajoutez BREVO_API_KEY et BREVO_SENDER_EMAIL dans les variables Railway avant l’envoi.", "error")
        return redirect(url_for("email_campaign_detail", campaign_id=campaign.id))
    if campaign.status == "draft":
        if request.form.get("confirm_send") != "yes":
            flash("Confirmez explicitement l’envoi.", "error")
            return redirect(url_for("email_campaign_detail", campaign_id=campaign.id))
        _campaign_prepare_recipients(campaign)
    if campaign.status in {"sending", "partial"}:
        result = _campaign_send_batch(campaign, 10)
        flash(f"Lot traité : {result['sent']} envoyé(s), {result['failed']} échec(s), {result['pending']} restant(s).", "success")
    else:
        flash("Cette campagne ne peut plus être envoyée dans son état actuel.", "error")
    return redirect(url_for("email_campaign_detail", campaign_id=campaign.id))


@app.route("/api/v1/docs")
def campaign_api_docs():
    return {
        "name": "PUNA DIGITAL Email Campaign API", "version": "1.0",
        "authentication": "Authorization: Bearer <CAMPAIGN_API_KEY>",
        "base_url": request.url_root.rstrip("/"),
        "endpoints": [
            {"method": "POST", "path": "/api/v1/email-campaigns", "description": "Créer un brouillon.",
             "json": {"title": "Information officielle", "subject": "Bonjour {first_name}",
                      "body": "Message institutionnel.", "province": "Kinshasa (facultatif)"}},
            {"method": "POST", "path": "/api/v1/email-campaigns/{id}/send",
             "description": "Démarrer l’envoi ou traiter le prochain lot de 10 e-mails.", "json": {"confirm": True}},
            {"method": "GET", "path": "/api/v1/email-campaigns/{id}", "description": "Lire le statut et les compteurs."}
        ],
        "placeholders": ["{first_name}", "{last_name}", "{member_number}", "{reference}"],
        "recipients": "Membres approuvés ayant accepté le traitement de leurs données; adresses dédupliquées.",
        "batch_size": 10
    }


def _campaign_api_authorized():
    expected = os.environ.get("CAMPAIGN_API_KEY", "").strip()
    supplied = request.headers.get("Authorization", "")
    token = supplied[7:].strip() if supplied.startswith("Bearer ") else ""
    return bool(expected and token and secrets.compare_digest(expected, token))


@app.route("/api/v1/email-campaigns", methods=["POST"])
def campaign_api_create():
    if not _campaign_api_authorized():
        return {"error": "unauthorized", "message": "Clé API absente ou invalide."}, 401
    data = request.get_json(silent=True) or {}
    title, subject, body = str(data.get("title", "")).strip()[:160], str(data.get("subject", "")).strip()[:200], str(data.get("body", "")).strip()
    province = str(data.get("province", "")).strip()[:100] or None
    if not title or not subject or not body or len(body) > 12000:
        return {"error": "invalid_request", "message": "title, subject et body sont obligatoires; body limité à 12 000 caractères."}, 400
    campaign = EmailCampaign(title=title, subject=subject, body=body, province=province, status="draft")
    db.session.add(campaign)
    db.session.commit()
    return {"id": campaign.id, "status": campaign.status,
            "detail_url": url_for("email_campaign_detail", campaign_id=campaign.id, _external=True)}, 201


@app.route("/api/v1/email-campaigns/<int:campaign_id>/send", methods=["POST"])
def campaign_api_send(campaign_id):
    if not _campaign_api_authorized():
        return {"error": "unauthorized", "message": "Clé API absente ou invalide."}, 401
    campaign = db.get_or_404(EmailCampaign, campaign_id)
    data = request.get_json(silent=True) or {}
    if not _email_api_is_configured():
        return {"error": "smtp_not_configured", "message": "La configuration SMTP doit être ajoutée dans Railway avant l’envoi."}, 503
    if campaign.status == "draft":
        if data.get("confirm") is not True:
            return {"error": "confirmation_required", "message": "Envoyez confirm=true pour confirmer explicitement."}, 400
        _campaign_prepare_recipients(campaign)
    result = _campaign_send_batch(campaign, 20) if campaign.status in {"sending", "partial"} else {"sent": 0, "failed": 0, "pending": 0}
    return {"id": campaign.id, "status": campaign.status, "total": campaign.total_recipients,
            "sent_total": campaign.sent_count, "failed_total": campaign.failed_count, **result}, 200


@app.route("/api/v1/email-campaigns/<int:campaign_id>")
def campaign_api_status(campaign_id):
    if not _campaign_api_authorized():
        return {"error": "unauthorized", "message": "Clé API absente ou invalide."}, 401
    campaign = db.get_or_404(EmailCampaign, campaign_id)
    pending = EmailCampaignRecipient.query.filter_by(campaign_id=campaign.id, status="pending").count()
    return {"id": campaign.id, "title": campaign.title, "status": campaign.status,
            "total": campaign.total_recipients, "sent": campaign.sent_count,
            "failed": campaign.failed_count, "pending": pending}, 200


@app.route("/robots.txt")
def robots_txt():
    """Consignes d'exploration pour les moteurs de recherche."""
    rules = [
        "User-agent: *",
        "Allow: /",
        "Disallow: /connexion",
        "Disallow: /administration",
        "Disallow: /gestion",
        "Disallow: /espace-membre/",
        "Disallow: /membres/",
        "Disallow: /parametres/",
        "Disallow: /finances/",
        "Disallow: /api/",
        "Disallow: /webhooks/",
        "Sitemap: https://punardc.org/sitemap.xml",
        ""
    ]
    return app.response_class("\n".join(rules), mimetype="text/plain")


@app.route("/sitemap.xml")
def sitemap_xml():
    """Sitemap XML actualisé avec toutes les ressources publiques indexables."""
    base_url = "https://punardc.org"
    lastmod = datetime.now(timezone.utc).date().isoformat()
    public_urls = [
        ("/", lastmod),
        ("/adhesion", lastmod),
        ("/suivi", lastmod),
        ("/cotisation", lastmod),
        ("/representants/jean-didier-bolikango", lastmod),
        ("/representants/elysee-bokumwana-maposo", lastmod),
        ("/activites/archives", lastmod),
    ]

    # Ajouter automatiquement les fiches publiques des représentants actifs.
    for official in PartyOfficial.query.filter_by(active=True).order_by(PartyOfficial.id.asc()).all():
        public_urls.append((
            url_for("public_official_detail", official_id=official.id),
            (official.updated_at.date().isoformat()
             if getattr(official, "updated_at", None)
             else lastmod),
        ))

    # Seuls les documents explicitement marqués publics sont indexés.
    for document in PartyDocument.query.filter_by(is_public=True).order_by(PartyDocument.id.asc()).all():
        public_urls.append((
            url_for("download_public_document", document_id=document.id),
            document.uploaded_at.date().isoformat() if document.uploaded_at else lastmod,
        ))

    # Pages individuelles des actualités publiées.
    for item in _illustrated_news().order_by(PartyNews.id.asc()).all():
        public_urls.append((
            url_for("public_news_detail", news_id=item.id),
            item.published_at.date().isoformat() if item.published_at else
            (item.created_at.date().isoformat() if item.created_at else lastmod),
        ))

    # Pages individuelles des activités publiques non annulées.
    for item in PartyEvent.query.filter(~PartyEvent.status.in_(
        ["cancelled", "annulee", "annulée", "draft", "brouillon"]
    )).order_by(PartyEvent.id.asc()).all():
        public_urls.append((
            url_for("public_event_detail", event_id=item.id),
            item.created_at.date().isoformat() if item.created_at else lastmod,
        ))

    # Dédupliquer les URL sans perdre leur ordre.
    seen = set()
    entries = []
    for path, modified in public_urls:
        absolute_url = base_url + path
        if absolute_url in seen:
            continue
        seen.add(absolute_url)
        entries.append(
            "<url><loc>{}</loc><lastmod>{}</lastmod></url>".format(
                escape(absolute_url), escape(modified or lastmod)
            )
        )

    xml = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">'
        + "".join(entries)
        + "</urlset>"
    )
    response = app.response_class(xml, mimetype="application/xml")
    response.headers["Cache-Control"] = "public, max-age=3600"
    return response


@app.route("/health")
def healthcheck():
    try:
        db.session.execute(text("SELECT 1"))
        return {"status": "ok", "service": "PUNA DIGITAL", "database": db.engine.dialect.name}, 200
    except Exception:
        db.session.rollback()
        app.logger.exception("Health check: database unavailable")
        return {"status": "error", "service": "PUNA DIGITAL", "database": "unavailable"}, 503

PUNA_PRESS_ITEMS = [
    {
        "source": "Actu30",
        "date": "18 septembre 2026",
        "title": "Christian Iyeni Engulu prend la tête du comité de Kinshasa",
        "summary": "Le nouveau président provincial présente ses priorités pour les structures locales du parti dans la capitale.",
        "image": "https://actu30.cd/app/uploads/2026/09/d01ecce2-207b-41c4-be73-b0736d007523.jpeg",
        "url": "https://actu30.cd/2026/09/kinshasa-apres-sa-nomination-christian-iyeni-engulu-promet-de-renforcer-limplantation-du-puna-dans-la-capitale/"
    },
    {
        "source": "Actu30",
        "date": "30 juin 2026",
        "title": "Le conclave désigne une nouvelle secrétaire générale",
        "summary": "Réunis à Kinshasa du 27 au 30 juin, les délégués ont confié le secrétariat général à Joséphine Pacifique Lokumu.",
        "image": "https://actu30.cd/app/uploads/2026/06/IMG-20260701-WA0008.jpg",
        "url": "https://actu30.cd/2026/06/puna-la-famille-politique-delysee-bokumwana-designe-josephine-lukumu-comme-secretaire-generale/"
    },
    {
        "source": "Actualité.cd",
        "date": "30 juin 2026",
        "title": "Les recommandations du conclave sur la Constitution",
        "summary": "Le compte rendu présente les arguments avancés par le parti en faveur d’une réforme constitutionnelle.",
        "image": "https://actualite.cd/sites/default/files/styles/1200_630/public/2026-06/IMG-20260630-WA0152.jpg?itok=U_-hZLSA",
        "url": "https://actualite.cd/index.php/2026/06/30/kinshasa-le-puna-du-vice-ministre-du-budget-soutient-la-reforme-constitutionnelle-pour"
    },
    {
        "source": "Actualité en Bref",
        "date": "23 mai 2026",
        "title": "La Ligue des jeunes s’exprime sur les critiques visant Élysé Bokumwana",
        "summary": "Dans une déclaration publiée en mai, la Ligue des jeunes prend position et rappelle son soutien au vice-ministre du Budget.",
        "image": "https://actualiteenbref.cd/wp-content/uploads/2026/05/IMG-20260523-WA0038.jpg",
        "url": "https://actualiteenbref.cd/puna-la-ligue-des-jeunes-denonce-des-attaques-contre-elyse-bokumwana-maposo-et-affiche-son-soutien-au-vice-ministre-du-budget/"
    },
    {
        "source": "DeskNews",
        "date": "29 mars 2026",
        "title": "Au Kwilu, les membres du PUNA se réunissent à Bandundu",
        "summary": "DeskNews revient sur l’accueil réservé à Élysé Bokumwana Maposo lors de son déplacement dans le chef-lieu du Kwilu.",
        "image": "https://desknews.cd/app/uploads/2026/03/IMG-20260329-WA0014.jpg",
        "url": "https://desknews.cd/2026/03/29/kwilu-le-puna-demontre-sa-vitalite-lors-de-larrivee-de-son-president/"
    },
    {
        "source": "Actualité en Bref",
        "date": "16 mai 2022",
        "title": "Archives du Kwilu · Une mission de la direction nationale",
        "summary": "En mai 2022, une délégation du PUNA se rend dans la province pour y relancer les activités du parti.",
        "image": "https://actualiteenbref.cd/wp-content/uploads/2022/05/IMG-20220515-WA0096.jpg",
        "url": "https://actualiteenbref.cd/redynamisation-du-puna-une-equipe-en-mission-officielle/"
    }
]


def _illustrated_news():
    return PartyNews.query.filter(PartyNews.is_published.is_(True), db.or_(
        PartyNews.image_data.isnot(None), PartyNews.image_url.like("https://%")))


@app.route("/")
def public_home():
    # Initialiser une seule fois les profils institutionnels historiques.
    defaults = [
        ("Jean Didier Bolikango", "Fondateur du PUNA",
         "PRÉSENTATION\nEnseignant, journaliste, écrivain et homme politique congolais, Jean Didier Bolikango appartient à la génération des pionniers de l’indépendance de la République démocratique du Congo.\n\nORIGINES ET FORMATION\nJean Bolikango est né à Léopoldville, aujourd’hui Kinshasa, le 4 février 1909. Les notices historiques le présentent comme un intellectuel formé dans l’environnement éducatif des missionnaires de Scheut. Les détails supplémentaires de sa formation initiale seront complétés après validation par les archives familiales ou institutionnelles.\n\nENSEIGNEMENT ET CULTURE\nIl a enseigné au Collège Saint-Joseph de Kinshasa de 1926 à 1958. Selon l’Agence Fides, il a contribué à la formation de plus de 1 300 élèves durant cette période. Il a également représenté l’enseignement catholique à l’Exposition universelle de Bruxelles en 1958 et a travaillé sur les langues bantu à l’Université de Gand.\n\nENGAGEMENT POLITIQUE ET INDÉPENDANCE\nEngagé dans la vie politique à la veille de l’indépendance, il a participé aux conférences de la Table ronde de Bruxelles. Il a dirigé le Parti de l’Unité Nationale (PUNA), dont il est reconnu comme le fondateur, et a pris part aux institutions de la jeune République. Il a notamment exercé des responsabilités ministérielles et vice-premières ministérielles dans les gouvernements de la Première République.\n\nHÉRITAGE AU SEIN DU PUNA\nLe PUNA porte l’héritage politique de Jean Didier Bolikango. Son parcours rappelle l’importance de l’éducation, de la participation politique et de l’unité nationale dans l’histoire du Congo. Le parti lui rend régulièrement hommage comme à son président fondateur.\n\nSOURCES DOCUMENTAIRES\nAgence Fides (24 février 2007) ; Actu30 (1er juillet 2025) ; Musée royal de l’Afrique centrale ; Historical Dictionary of the Democratic Republic of the Congo.",
         "1909-02-04", "1982-02-17", "/static/images/jean-didier-bolikango.jpg"),
        ("Élysé Bokumwana Maposo", "Autorité morale du PUNA",
         "PRÉSENTATION\nÉlysé Bokumwana Maposo est un homme politique congolais originaire du territoire de Bongandanga, dans la province de la Mongala. Il est présenté par le PUNA comme son autorité morale.\n\nORIGINES ET FORMATION\nSelon la notice biographique publiée par le ministère du Budget, Élysé Bokumwana Maposo est né le 5 juin 1962 à Pimu, dans le secteur de Boso Djanoa, territoire de Bongandanga, province de la Mongala. Il est licencié en sciences économiques, option gestion financière, de l’Université Libre de Kinshasa.\n\nPARCOURS PROFESSIONNEL ET EXPERTISE\nIl a travaillé au ministère de la Santé publique, notamment comme conseiller financier. Son parcours de formation comprend des programmes en finances publiques, gestion de projets, suivi et évaluation, ainsi que des formations organisées avec l’appui de la Banque mondiale. Ces expériences sont rapportées dans sa notice institutionnelle publiée par le ministère du Budget.\n\nPARCOURS POLITIQUE ET RESPONSABILITÉS PUBLIQUES\nIl a été élu député national dans la circonscription de Bongandanga lors des législatures de 2011 et de 2018. Il a exercé des responsabilités au sein de la commission économique et financière de l’Assemblée nationale. Il a ensuite été nommé vice-ministre du Budget. Les notices institutionnelles consultées permettent de documenter ces étapes de son parcours.\n\nRESPONSABILITÉ AU SEIN DU PUNA\nÉlysé Bokumwana Maposo est présenté comme l’autorité morale du Parti de l’Unité Nationale. À l’occasion de la commémoration de l’indépendance, le 30 juin 2025, il a rendu hommage à Jean Didier Bolikango, fondateur du PUNA, et a appelé à la valorisation de son héritage historique.\n\nSOURCES DOCUMENTAIRES\nMinistère du Budget ; Assemblée nationale ; 7sur7.cd (30 juin 2025).",
         "1962-06-05", "", "/static/images/elysee-bokumwana-maposo.jpg"),
        ("Joséphine Pacifique Lokumu Esemoti", "Secrétaire générale du PUNA · Députée nationale de Basankusu",
         "PRÉSENTATION\nJoséphine Pacifique Lokumu Esemoti est une femme politique congolaise et députée nationale élue dans la circonscription de Basankusu, province de l’Équateur. Depuis la restructuration du Parti de l’Unité Nationale (PUNA) annoncée à l’issue du conclave de juin 2026, elle exerce les fonctions de Secrétaire générale du parti.\n\nPARCOURS PARLEMENTAIRE\nÉlue députée nationale pour Basankusu, dans la province de l’Équateur, elle siège à l’Assemblée nationale au cours de la législature 2024-2028. La fiche officielle de l’Assemblée nationale indique son mandat en cours et son appartenance à la commission permanente « Égalité de chances, famille et enfant ».\n\nRESPONSABILITÉS AU SEIN DE LA COMMISSION\nLa page officielle de la commission parlementaire la répertorie comme vice-présidente du bureau de la commission « Égalité de chances, famille et enfant ». Cette responsabilité porte sur les questions relatives à l’égalité des chances, à la famille et à la protection de l’enfant.\n\nRESPONSABILITÉ AU SEIN DU PUNA\nLe 30 juin 2026, à l’issue du conclave du PUNA tenu à Kinshasa, Joséphine Pacifique Lokumu Esemoti a été désignée Secrétaire générale du parti. À ce titre, elle participe à la coordination et au suivi de l’administration politique et organisationnelle du PUNA, sous l’autorité des organes dirigeants du parti.\n\nSOURCES DOCUMENTAIRES\nAssemblée nationale de la RDC – fiche de la députée Joséphine Pacifique Lokumu Esemoti.\nAssemblée nationale de la RDC – Commission permanente « Égalité de chances, famille et enfant ».\nActu30 – « PUNA : la famille politique d’Elysée Bokumwana désigne Josephine Lukumu comme secrétaire générale », 30 juin 2026.\nCENI – Liste définitive des élus à la députation nationale, province de l’Équateur, circonscription de Basankusu.",
         "", "", ""),

    ]
    # Initialisation non destructive, sans recréation d'une fiche supprimée.
    for name, title, biography, start_date, end_date, portrait_url in defaults:
        key = _official_seed_key(name)
        if ApplicationSetting.query.filter_by(key=key).first():
            continue
        exists = PartyOfficial.query.filter(
            db.func.lower(db.func.trim(PartyOfficial.full_name)) == name.lower()
        ).first()
        if exists is None:
            db.session.add(PartyOfficial(
                full_name=name, title=title, biography=biography,
                start_date=start_date, end_date=end_date,
                portrait_url=portrait_url, active=True,
                sort_order=OFFICIAL_INITIAL_ORDER[name.casefold()]
            ))
        _remember_official_seed(name)
    db.session.commit()
    officials = PartyOfficial.query.filter_by(active=True).order_by(*_official_order()).all()
    news=_illustrated_news().order_by(PartyNews.published_at.desc(),PartyNews.created_at.desc()).limit(6).all()
    events=PartyEvent.query.filter(PartyEvent.starts_at>=datetime.now(timezone.utc)).order_by(PartyEvent.starts_at.asc()).limit(4).all()
    docs=PartyDocument.query.filter_by(is_public=True).order_by(PartyDocument.uploaded_at.desc()).limit(8).all()
    slides=HomeCarouselSlide.query.filter_by(active=True).order_by(HomeCarouselSlide.sort_order.asc(),HomeCarouselSlide.id.asc()).all()
    public_media_items=_public_media_query().limit(18).all()
    public_gallery_officials=[item for item in officials if item.portrait_data or item.portrait_url]
    return render_template("public.html",published_news=news,upcoming_events=events,public_documents=docs,public_representatives=officials,home_slides=slides,public_media_items=public_media_items,public_gallery_officials=public_gallery_officials,press_items=PUNA_PRESS_ITEMS)


@app.route("/representants")
def public_officials_directory():
    page = max(1, request.args.get("page", 1, type=int))
    officials = PartyOfficial.query.filter_by(active=True).order_by(
        *_official_order()
    ).paginate(page=page, per_page=24, error_out=False)
    return render_template("public_directory.html", officials=officials)


@app.route("/galerie")
def public_gallery():
    page = max(1, request.args.get("page", 1, type=int))
    kind = request.args.get("type", "")
    album = request.args.get("album", "").strip()[:120]
    query = _public_media_query()
    if kind in {"image", "video"}:
        query = query.filter_by(media_type=kind)
    else:
        kind = ""
    if album:
        query = query.filter_by(album=album)
    albums = [row[0] for row in db.session.query(PartyMedia.album).filter_by(
        is_public=True, is_archived=False
    ).distinct().order_by(PartyMedia.album).all() if row[0]]
    items = query.paginate(page=page, per_page=24, error_out=False)
    return render_template("public_gallery.html", items=items, kind=kind, album=album, albums=albums)


@app.route("/representants/fiche/<int:official_id>")
def public_official_detail(official_id):
    official=db.session.get(PartyOfficial,official_id) or abort(404)
    if not official.active:
        abort(404)
    return render_template("representant_officiel.html", representative=official)

@app.route("/actualites/<int:news_id>")
def public_news_detail(news_id):
    item=_illustrated_news().filter_by(id=news_id).first_or_404()
    if not item.is_published:
        abort(404)
    canonical = url_for("public_news_detail",news_id=item.id,_external=True)
    image_url = (url_for("news_image",news_id=item.id,_external=True) if item.image_data
                 else item.image_url or url_for("brand_logo",key="primary",_external=True))
    news_schema = {
        "@context": "https://schema.org",
        "@type": "NewsArticle",
        "headline": item.title,
        "description": item.summary,
        "datePublished": item.published_at.isoformat() if item.published_at else item.created_at.isoformat(),
        "image": [image_url],
        "mainEntityOfPage": canonical,
        "publisher": {"@type": "Organization", "name": "PUNA DIGITAL",
                      "url": "https://punardc.org"},
    }
    return render_template("public_news_detail.html", item=item, canonical_url=canonical, news_schema=news_schema)



@app.route("/activites/archives")
def public_events_archive():
    now=datetime.now(timezone.utc)
    archived=PartyEvent.query.filter(PartyEvent.starts_at < now).filter(
        ~PartyEvent.status.in_(["cancelled","annulee","annulée","draft","brouillon"])
    ).order_by(PartyEvent.starts_at.desc()).limit(100).all()
    return render_template("public_events_archive.html", events=archived)


@app.route("/communication/<kind>/<int:item_id>")
def public_share_poster(kind,item_id):
    if kind=="actualite":
        item=_illustrated_news().filter_by(id=item_id).first_or_404()
        if not item.is_published: abort(404)
        canonical=url_for("public_news_detail",news_id=item.id,_external=True)
        image=(url_for("news_image",news_id=item.id,_external=True) if item.image_data
               else item.image_url or url_for("brand_logo",key="primary",_external=True))
        description=item.summary
        date_label=(item.published_at.strftime("%d/%m/%Y") if item.published_at else item.created_at.strftime("%d/%m/%Y"))
    elif kind=="activite":
        item=db.session.get(PartyEvent,item_id) or abort(404)
        if (item.status or "").lower() in {"cancelled","annulee","annulée","draft","brouillon"}: abort(404)
        canonical=url_for("public_event_detail",event_id=item.id,_external=True)
        image=url_for("brand_logo",key="primary",_external=True)
        description=item.description
        date_label=item.starts_at.strftime("%d/%m/%Y · %H:%M")
    else:
        abort(404)
    share_text=f"{item.title} — {description[:260]} {canonical}"
    return render_template("public_share_poster.html",item=item,kind=kind,canonical_url=canonical,
                           image_url=image,description=description,date_label=date_label,share_text=share_text)

@app.route("/activites/<int:event_id>")
def public_event_detail(event_id):
    item=db.session.get(PartyEvent,event_id) or abort(404)
    if (item.status or "").lower() in {"cancelled","annulee","annulée","draft","brouillon"}:
        abort(404)
    canonical = url_for("public_event_detail",event_id=item.id,_external=True)
    event_schema = {
        "@context": "https://schema.org",
        "@type": "Event",
        "name": item.title,
        "description": item.description,
        "startDate": item.starts_at.isoformat() if item.starts_at else None,
        "endDate": item.ends_at.isoformat() if item.ends_at else None,
        "eventStatus": "https://schema.org/EventScheduled",
        "eventAttendanceMode": "https://schema.org/OfflineEventAttendanceMode",
        "location": {"@type": "Place", "name": item.location or "Lieu à confirmer",
                     "address": {"@type": "PostalAddress", "addressCountry": "CD"}},
        "organizer": {"@type": "Organization", "name": "Parti de l’Unité Nationale (PUNA)",
                      "url": "https://punardc.org"},
        "url": canonical,
    }
    return render_template("public_event_detail.html", item=item, canonical_url=canonical, event_schema=event_schema)



REPRESENTANTS_PUNA = {
 "jean-didier-bolikango": {
  "name":"Jean Didier Bolikango","role":"Fondateur du Parti de l’Unité Nationale","dates":"4 février 1909 – 17 février 1982","image":"images/jean-didier-bolikango.jpg",
  "intro":"Enseignant, journaliste, écrivain et homme politique congolais, Jean Didier Bolikango appartient à la génération des pionniers de l’indépendance de la République démocratique du Congo.",
  "sections":[
   {"title":"Origines et formation","body":"Jean Bolikango est né à Léopoldville, aujourd’hui Kinshasa, le 4 février 1909. Les notices historiques le présentent comme un intellectuel formé dans l’environnement éducatif des missionnaires de Scheut. Les détails supplémentaires de sa formation initiale seront complétés après validation par les archives familiales ou institutionnelles."},
   {"title":"Parcours dans l’enseignement et la culture","body":"Il a enseigné au Collège Saint-Joseph de Kinshasa de 1926 à 1958. Selon l’Agence Fides, il a contribué à la formation de plus de 1 300 élèves durant cette période. Il a également représenté l’enseignement catholique à l’Exposition universelle de Bruxelles en 1958 et a travaillé sur les langues bantu à l’Université de Gand."},
   {"title":"Engagement politique et indépendance","body":"Engagé dans la vie politique à la veille de l’indépendance, il a participé aux conférences de la Table ronde de Bruxelles. Il a dirigé le Parti de l’Unité Nationale (PUNA), dont il est reconnu comme le fondateur, et a pris part aux institutions de la jeune République. Il a notamment exercé des responsabilités ministérielles et vice-premières ministérielles dans les gouvernements de la Première République."},
   {"title":"Héritage au sein du PUNA","body":"Le PUNA porte l’héritage politique de Jean Didier Bolikango. Son parcours rappelle l’importance de l’éducation, de la participation politique et de l’unité nationale dans l’histoire du Congo. Le parti lui rend régulièrement hommage comme à son président fondateur."}
  ],
  "sources":[
   {"label":"Agence Fides – Une fondation pour rappeler Jean Bolikango (24 février 2007)","url":"https://www.fides.org/fr/news/8812-AFRIQUE_CONGO_RD_Une_fondation_pour_rappeler_Jean_Bolikango_intellectuel_et_politicien_catholique_qui_s_est_depense_toute_sa_vie_pour_les_jeunes"},
   {"label":"Actu30 – Le PUNA ravive l’héritage de Jean Bolikango (1er juillet 2025)","url":"https://actu30.cd/2025/07/30-juin-le-puna-parti-politique-delyse-bokumwana-ravive-lheritage-de-jean-bolikango/"},
   {"label":"Musée royal de l’Afrique centrale – Les acteurs de l’Indépendance","url":"https://www.afrikamuseum.be/fr/discover/focus_collections/display_object?objectid=32683"},
   {"label":"Historical Dictionary of the Democratic Republic of the Congo","url":"https://shcas.shnu.edu.cn/_upload/article/files/dc/3d/863da74f4f1dbe922dc9702d9de9/a6f95c07-9183-4c78-a7c4-ec5ea565507a.pdf"}
  ]
 },
 "elysee-bokumwana-maposo": {
  "name":"Élysé Bokumwana Maposo","role":"Autorité morale du Parti de l’Unité Nationale","dates":"Né le 5 juin 1962 à Pimu, Mongala","image":"images/elysee-bokumwana-maposo.jpg",
  "intro":"Élysé Bokumwana Maposo est un homme politique congolais originaire du territoire de Bongandanga, dans la province de la Mongala. Il est présenté par le PUNA comme son autorité morale.",
  "sections":[
   {"title":"Origines et formation","body":"Selon la notice biographique publiée par le ministère du Budget, Élysé Bokumwana Maposo est né le 5 juin 1962 à Pimu, dans le secteur de Boso Djanoa, territoire de Bongandanga, province de la Mongala. Il est licencié en sciences économiques, option gestion financière, de l’Université Libre de Kinshasa."},
   {"title":"Parcours professionnel et expertise","body":"Il a travaillé au ministère de la Santé publique, notamment comme conseiller financier. Son parcours de formation comprend des programmes en finances publiques, gestion de projets, suivi et évaluation, ainsi que des formations organisées avec l’appui de la Banque mondiale. Ces expériences sont rapportées dans sa notice institutionnelle publiée par le ministère du Budget."},
   {"title":"Parcours politique et responsabilités publiques","body":"Il a été élu député national dans la circonscription de Bongandanga lors des législatures de 2011 et de 2018. Il a exercé des responsabilités au sein de la commission économique et financière de l’Assemblée nationale. Il a ensuite été nommé vice-ministre du Budget. Les notices institutionnelles consultées permettent de documenter ces étapes de son parcours."},
   {"title":"Responsabilité au sein du PUNA","body":"Élysé Bokumwana Maposo est présenté comme l’autorité morale du Parti de l’Unité Nationale. À l’occasion de la commémoration de l’indépendance, le 30 juin 2025, il a rendu hommage à Jean Didier Bolikango, fondateur du PUNA, et a appelé à la valorisation de son héritage historique."}
  ],
  "sources":[
   {"label":"Ministère du Budget – Notice biographique d’Élysé Bokumwana Maposo","url":"https://budget.gouv.cd/le-vice-ministre-du-budget/"},
   {"label":"Assemblée nationale – Fiche de Bokumwana Maposo Élysé","url":"https://assembleenationale.cd/deputes/bokumwana-maposo-elise/"},
   {"label":"7sur7.cd – Le PUNA rend hommage à Jean Didier Bolikango (30 juin 2025)","url":"https://7sur7.cd/2025/06/30/30-juin-le-parti-puna-plaide-pour-la-valorisation-de-jean-didier-bolikango-un-des-peres"}
  ]
 }
}

@app.route("/representants/<slug>")
def representant_detail(slug):
    representative = REPRESENTANTS_PUNA.get(slug)
    if representative is None:
        abort(404)
    official = PartyOfficial.query.filter(
        db.func.lower(db.func.trim(PartyOfficial.full_name)) == representative["name"].lower()
    ).order_by(PartyOfficial.id.asc()).first()
    if official is None or not official.active:
        abort(404)
    return redirect(url_for("public_official_detail", official_id=official.id), code=301)

@app.route("/service-worker.js")
def membership_service_worker():
    response=send_file(os.path.join(app.root_path,"static","service-worker.js"),mimetype="application/javascript")
    response.headers["Service-Worker-Allowed"]="/"
    response.headers["Cache-Control"]="no-cache"
    return response





def _membership_submission(local_mode=False):
    try:
        with open(os.path.join(app.root_path,"static","data","rdc-administrative.json"),encoding="utf-8") as geo_file:
            geo_data=json.load(geo_file)
        if not isinstance(geo_data.get("provinces"),list) or not geo_data["provinces"]:
            raise ValueError("Référentiel géographique vide")
    except (OSError,ValueError,KeyError):
        app.logger.exception("Impossible de charger le référentiel géographique PUNA.")
        geo_data={"provinces":[],"kinshasa":{"districts":{},"communes":[]}}
    data={}
    if request.method=="POST":
        keys=("last_name","post_nom","first_name","birth_place","birth_date","nationality","civil_status","residence_country","residence_region","residence_city","province","capital","district","territory","commune","current_locality","origin_province","origin_district","origin_territory","origin_commune","origin_locality","physical_address","phone","email","federation","engagement_quality")
        data={k:request.form.get(k,"").strip() for k in keys}
        data["category"]=request.form.get("category","effectif").strip().lower()
        data["consent"]=request.form.get("consent")=="yes"
        selected_languages = list(dict.fromkeys(request.form.getlist("notification_languages")))
        data["notification_languages"] = [lang for lang in selected_languages if lang in SUPPORTED_LANGUAGES][:2] or ["fr"]
        education=[x for x in request.form.getlist("education_levels") if x in {"Primaire","Secondaire","1er cycle","2ème cycle","3ème cycle"}]
        signature=request.form.get("signature_data","").strip()
        photo=request.files.get("photo")
        errors=[]
        for key in keys:
            column=MembershipApplication.__table__.columns.get(key)
            limit=getattr(getattr(column,"type",None),"length",None)
            if limit and len(data[key])>limit:
                errors.append(f"Un champ dépasse la longueur autorisée ({limit} caractères). Réduisez sa longueur : {key}.")
        if len(data["residence_city"])>100:
            errors.append("La ville de résidence doit contenir au maximum 100 caractères.")
        if len(selected_languages) > 2 or any(lang not in SUPPORTED_LANGUAGES for lang in selected_languages):
            errors.append("Sélectionnez une ou deux langues de notification valides.")
        if request.form.get("website_url","").strip():
            errors.append("La demande n’a pas pu être vérifiée.")
        # Le contrôle anti-robot Google sera ajouté après l’acquisition du nom de domaine.
        required=("last_name","first_name","birth_place","birth_date","nationality","civil_status","residence_country","physical_address","phone","federation","origin_province")
        is_drc=data.get("residence_country")=="République démocratique du Congo"
        if not data.get("residence_country"):
            errors.append("Sélectionnez votre pays de résidence.")
        if is_drc:
            if data.get("province") == "Kinshasa":
                if not data.get("district") or not data.get("commune"):
                    errors.append("Pour Kinshasa, sélectionnez le district et la commune.")
            elif not data.get("territory"):
                errors.append("Sélectionnez le territoire de votre province.")
        elif not data.get("residence_city"):
            errors.append("Indiquez votre ville de résidence à l’étranger.")
        if is_drc and not data.get("province"):
            errors.append("Sélectionnez votre province de résidence.")
        if any(not data[k] for k in required):
            errors.append("Veuillez compléter tous les champs obligatoires de la fiche.")
        try:
            province_ref=next((p for p in geo_data["provinces"] if p["name"]==data["province"]),None) if is_drc else None
            if not is_drc:
                pass
            elif not province_ref:
                errors.append("La province sélectionnée n’est pas reconnue.")
            elif data["province"]=="Kinshasa":
                valid_communes=geo_data["kinshasa"]["districts"].get(data["district"],[])
                if data["commune"] not in valid_communes:
                    errors.append("Le district et la commune sélectionnés ne correspondent pas.")
            else:
                territory_ref=next((t for t in province_ref["territories"] if t["name"]==data["territory"]),None)
                if not territory_ref:
                    errors.append("Le territoire ne correspond pas à la province.")
                elif data["commune"] and data["commune"] not in territory_ref["subdivisions"]:
                    errors.append("La subdivision sélectionnée ne correspond pas au territoire.")
        except (TypeError,ValueError,KeyError):
            app.logger.exception("Référentiel administratif PUNA indisponible.")
            errors.append("Le référentiel administratif est momentanément indisponible.")
        # Validation indépendante des deux localisations : l'origine ne doit jamais
        # être déduite automatiquement de la résidence actuelle.
        if data.get("origin_province") == "Kinshasa":
            if not data.get("origin_district") or not data.get("origin_commune"):
                errors.append("Pour la province d’origine Kinshasa, sélectionnez le district et la commune.")
        elif not data.get("origin_territory"):
            errors.append("Sélectionnez le territoire ou la ville de la province d’origine.")
        try:
            origin_ref=next((p for p in geo_data["provinces"] if p["name"]==data["origin_province"]),None)
            if not origin_ref:
                errors.append("La province d’origine sélectionnée n’est pas reconnue.")
            elif data["origin_province"]=="Kinshasa":
                valid_origin=geo_data["kinshasa"]["districts"].get(data["origin_district"],[])
                if data["origin_commune"] not in valid_origin:
                    errors.append("Le district et la commune d’origine ne correspondent pas.")
            else:
                origin_territory=next((t for t in origin_ref["territories"] if t["name"]==data["origin_territory"]),None)
                if not origin_territory:
                    errors.append("Le territoire d’origine ne correspond pas à la province.")
                elif data["origin_commune"] and data["origin_commune"] not in origin_territory["subdivisions"]:
                    errors.append("La commune ou subdivision d’origine ne correspond pas au territoire.")
        except (TypeError,ValueError,KeyError):
            app.logger.exception("Référentiel administratif de la province d’origine indisponible.")
            errors.append("Le référentiel de la province d’origine est momentanément indisponible.")
        requested_category=data["category"]
        if requested_category not in {"effectif","sympathisant"}:
            errors.append("La catégorie demandée n’est pas valide.")
        try:
            born=date.fromisoformat(data["birth_date"])
            today=date.today()
            age=today.year-born.year-((today.month,today.day)<(born.month,born.day))
            if born>today:
                errors.append("La date de naissance ne peut pas être dans le futur.")
            elif requested_category=="effectif" and age<18:
                errors.append("Le statut de membre effectif est réservé aux personnes majeures conformément au règlement intérieur.")
        except ValueError:
            errors.append("La date de naissance est invalide.")
        if requested_category=="effectif":
            if data["nationality"].strip().lower() not in {"congolaise","congolais","rdc","congolaise (rdc)"}:
                errors.append("Le membre effectif doit être de nationalité congolaise. Vous pouvez demander la catégorie sympathisant si elle correspond à votre situation.")
        duplicate=MembershipApplication.query.filter(
            db.func.lower(MembershipApplication.first_name)==data["first_name"].lower(),
            db.func.lower(MembershipApplication.last_name)==data["last_name"].lower(),
            MembershipApplication.birth_date==data["birth_date"],
            MembershipApplication.phone==data["phone"]
        ).first()
        if duplicate:
            errors.append("Une demande similaire existe déjà. Utilisez la référence de suivi ou contactez le secrétariat.")
        if data["email"] and not re.fullmatch(r"[^\s@]+@[^\s@]+\.[^\s@]+",data["email"]):
            errors.append("L’adresse e-mail n’est pas valide.")
        if not education:
            errors.append("Sélectionnez au moins un niveau d’études.")
        if request.form.get("consent")!="yes":
            errors.append("La déclaration et le consentement doivent être acceptés.")
        valid_signature=False
        try:
            if not signature.startswith("data:image/png;base64,") or len(signature)>410000:
                raise ValueError("Signature absente ou trop volumineuse.")
            signature_bytes=base64.b64decode(signature.split(",",1)[1],validate=True)
            if not signature_bytes or len(signature_bytes)>300_000:
                raise ValueError("Taille de signature invalide.")
            with Image.open(BytesIO(signature_bytes),formats=["PNG"]) as sign_image:
                if sign_image.width*sign_image.height>2_000_000:
                    raise ValueError("Dimensions de signature trop grandes.")
                rgba=sign_image.convert("RGBA")
                # Un fond transparent ou blanc sans trait ne constitue pas une signature.
                if not any(alpha>20 and min(r,g,b)<210 for r,g,b,alpha in rgba.getdata()):
                    raise ValueError("Signature vide.")
            valid_signature=True
        except Exception:
            errors.append("Apposez une signature manuscrite valide dans la zone de signature.")
        if valid_signature:
            data["signature_data"]=signature
        photo_bytes=None
        photo_type=None
        if not photo or not photo.filename:
            errors.append("La photo d’identité est obligatoire.")
        else:
            photo_type=photo.mimetype or ""
            photo_bytes=photo.read(10*1024*1024+1)
            if not photo_bytes or len(photo_bytes)>10*1024*1024:
                errors.append("La photo doit être une image JPG, PNG ou WEBP de 10 Mo maximum.")
            else:
                try:
                    image=Image.open(BytesIO(photo_bytes))
                    if image.format not in {"JPEG","PNG","WEBP"} or image.width*image.height>30_000_000:
                        raise ValueError("Format ou dimensions non autorisés")
                    image=ImageOps.exif_transpose(image).convert("RGB")
                    image.thumbnail((900,900),Image.Resampling.LANCZOS)
                    optimized=BytesIO()
                    image.save(optimized,format="JPEG",quality=86,optimize=True)
                    photo_bytes=optimized.getvalue()
                    photo_type="image/jpeg"
                except Exception:
                    photo_bytes=None
                    errors.append("Le fichier photo est illisible ou invalide. Choisissez une image JPG, PNG ou WEBP.")
        if errors:
            if request.headers.get("X-PUNA-Offline-Sync")=="1":
                return jsonify(error=" ".join(errors)),400
            for error in errors:
                flash(error,"error")
            return render_template("adhesion.html",data=data,selected_education=education,
                local_mode=local_mode,geo_data=geo_data),400
        ref="PUNA-"+secrets.token_hex(5).upper()
        application=MembershipApplication(
            reference=ref,first_name=data["first_name"],last_name=data["last_name"],
            email=data["email"] or "",phone=data["phone"],
            notification_languages=",".join(data["notification_languages"]),
            province=data["province"] if is_drc else "Diaspora",
            city=(data["commune"] or data["territory"] or data["capital"]) if is_drc else data["residence_city"],
            residence_country=data["residence_country"],
            residence_region=data["residence_region"] if not is_drc else data["province"],
            residence_city=data["residence_city"] if not is_drc else (data["commune"] or data["territory"] or data["capital"]),
            category=requested_category,nationality=data["nationality"],consent=True,
            post_nom=data["post_nom"],birth_place=data["birth_place"],birth_date=data["birth_date"],
            civil_status=data["civil_status"],territory=(("District "+data["district"]+" · Commune "+data["commune"])
                if data["province"]=="Kinshasa" else data["territory"]),
            current_district=data["district"],current_territory=data["territory"],
            current_commune=data["commune"],current_locality=data["current_locality"],
            origin_province=data["origin_province"],origin_district=data["origin_district"],
            origin_territory=data["origin_territory"],origin_commune=data["origin_commune"],
            origin_locality=data["origin_locality"],
            physical_address=data["physical_address"],education_levels=", ".join(education),
            federation=data["federation"],engagement_quality=data["engagement_quality"],
            signature_data=signature,photo_data=photo_bytes,photo_mimetype=photo_type
        )
        try:
            db.session.add(application)
            db.session.flush()
            if local_mode:
                _audit("enregistrement local adhésion","adhésion",application.id,
                    f"{application.reference} · {application.last_name} {application.first_name}")
            db.session.commit()
        except Exception:
            db.session.rollback()
            app.logger.exception("Échec de l’enregistrement de la demande d’adhésion.")
            error="Le dossier n’a pas pu être enregistré. Réessayez dans quelques instants."
            if request.headers.get("X-PUNA-Offline-Sync")=="1":
                return jsonify(error=error),503
            flash(error,"error")
            return render_template("adhesion.html",data=data,selected_education=education,
                local_mode=local_mode,geo_data=geo_data),503
        # Une erreur de PDF ou de messagerie ne doit jamais masquer un dossier effectivement enregistré.
        email_sent=False
        if application.email:
            try:
                email_sent=_send_membership_document(application,
                    "FICHE DE DÉPÔT DE DEMANDE D’ADHÉSION",
                    "PUNA DIGITAL - Réception de votre demande d’adhésion",
                    f"Fiche-adhesion-{ref}.pdf")
            except Exception:
                app.logger.exception("Dossier d’adhésion enregistré ; envoi de la fiche impossible.")
        if request.headers.get("X-PUNA-Offline-Sync")=="1":
            return jsonify(reference=ref,recorded=True,email_sent=bool(email_sent)),201
        if local_mode:
            flash("Dossier local enregistré avec la fiche complète, la photo et la signature. Il est en attente de validation du Secrétariat.", "success")
            return redirect(url_for("gestion_membres"))
        return render_template("adhesion_confirmation.html",reference=ref,email_sent=email_sent,email=application.email,first_name=application.first_name,party_name="Parti de l’Unité Nationale")
    return render_template("adhesion.html",data=data,selected_education=[],
        local_mode=local_mode,geo_data=geo_data)


@app.route("/adhesion", methods=["GET","POST"])
def adhesion():
    return _membership_submission(local_mode=False)


DOCUMENT_DEFAULTS = {
    "sg_name": "Joséphine Pacifique LOKUMU",
    "sg_title": "Secrétaire Générale",
    "sg_address": "46, Av. Sendwe, Q/Matonge, C/Kalamu",
}


def _document_settings():
    values = DOCUMENT_DEFAULTS.copy()
    for row in ApplicationSetting.query.filter(ApplicationSetting.key.in_(values.keys())):
        values[row.key] = row.value
    for mark in DocumentMark.query.all():
        values[mark.kind] = "data:image/png;base64," + base64.b64encode(mark.data).decode("ascii")
    return values


def _read_marks():
    from PIL import Image, ImageOps
    import hashlib
    images = {}
    for key in ("recto", "signature", "stamp"):
        upload = request.files.get(key)
        if not upload or not upload.filename:
            continue
        raw = upload.read(3 * 1024 * 1024 + 1)
        if len(raw) > 3 * 1024 * 1024:
            raise ValueError
        if key == "recto" and hashlib.sha256(raw).hexdigest() != "472285dd36212c2f54bebc31de1372012dc7c29037097e7593218db895f87d92":
            raise ValueError
        with Image.open(BytesIO(raw), formats=["PNG", "JPEG", "WEBP"]) as source:
            if source.width * source.height > 12000000 or source.is_animated:
                raise ValueError
            im = ImageOps.exif_transpose(source).convert("RGBA")
        if key == "recto":
            # Séparer les encres bleues sans reprendre le texte ni le portrait.
            for name, box in (("stamp",(78,1016,301,1240)), ("signature",(240,1140,660,1311))):
                part = im.crop(box)
                for x in range(part.width):
                    for y in range(part.height):
                        r,g,b,a = part.getpixel((x,y))
                        in_seal = (x+box[0]-190)**2 + (y+box[1]-1129)**2 <= 111**2
                        if (name == "stamp") != in_seal or b-min(r,g)<15:
                            part.putpixel((x,y),(0,0,0,0))
                images[name] = part
        else:
            images[key] = im
    result = {}
    for key, im in images.items():
        im.thumbnail((900, 600))
        im.info.clear()
        output = BytesIO()
        im.save(output, "PNG")
        result[key] = output.getvalue()
    return result


@app.route("/parametres/cartes",methods=["GET","POST"])
@role_required("super_admin")
def manage_member_cards():
    doc = _document_settings()
    if request.method == "POST":
        from PIL.Image import DecompressionBombError
        values = {k: request.form.get(k,"").strip() for k in DOCUMENT_DEFAULTS}
        try:
            marks = _read_marks()
            if any(not v or len(v)>90 for v in values.values()):
                raise ValueError
            if "recto" in request.files and request.files["recto"].filename and values["sg_name"] != DOCUMENT_DEFAULTS["sg_name"]:
                raise ValueError
        except (OSError, ValueError, SyntaxError, DecompressionBombError):
            flash("Vérifiez les champs et les images. L’import groupé exige le recto original de Joséphine Pacifique LOKUMU.", "error")
            return redirect(url_for("manage_member_cards"))
        for key, value in values.items():
            row = ApplicationSetting.query.filter_by(key=key).first()
            if row is None:
                db.session.add(ApplicationSetting(key=key, value=value))
            else:
                row.value = value
        for key in ("signature", "stamp"):
            if key in marks:
                db.session.merge(DocumentMark(kind=key, data=marks[key]))
            elif request.form.get("remove_"+key) or (key=="signature" and values["sg_name"]!=doc["sg_name"]):
                row = db.session.get(DocumentMark, key)
                if row:
                    db.session.delete(row)
        _audit("configuration cartes membres","paramètres",None,"Cartes et reçus · identité et marques officielles")
        db.session.commit()
        flash("Réglages enregistrés pour les cartes et les reçus.", "success")
        return redirect(url_for("manage_member_cards"))
    return render_template("member_cards_admin.html", doc=doc)


def _card_period(value=None):
    from datetime import timedelta
    kin = timezone(timedelta(hours=1))
    start = datetime.fromisoformat(value.replace("Z","+00:00")) if value else datetime.now(kin)
    start = start.replace(tzinfo=start.tzinfo or timezone.utc).astimezone(kin).date()
    try:
        end = start.replace(year=start.year+1)
    except ValueError:
        end = start.replace(year=start.year+1,day=28)
    return dict(issue_date=start.strftime("%d/%m/%Y"),valid_until=end.strftime("%d/%m/%Y"),
                expired=datetime.now(kin).date()>end)


@app.route("/membres/<reference>/carte/delivrer",methods=["POST"])
@role_required("super_admin","secretariat","organisation")
def issue_member_card(reference):
    member=MembershipApplication.query.filter_by(reference=reference,status="approved").first_or_404()
    if not _admin_scope_allows_member(member): abort(404)
    db.session.query(MembershipApplication.id).filter_by(id=member.id).with_for_update().one()
    key="card_issued_"+str(member.id)
    setting=ApplicationSetting.query.filter_by(key=key).first()
    if not setting or (request.form.get("renew")=="yes" and _card_period(setting.value)["expired"]):
        issued=datetime.now(timezone.utc).isoformat()
        if setting is None: db.session.add(ApplicationSetting(key=key,value=issued))
        else: setting.value=issued
        _audit("délivrance carte membre","adhésion",member.id,member.member_number or member.reference)
        db.session.commit()
    return redirect(url_for("carte_membre",reference=reference,imprimer=1))


@app.route("/membres/<reference>/carte")
@role_required("super_admin","secretariat","organisation")
def carte_membre(reference):
    member=MembershipApplication.query.filter_by(reference=reference,status="approved").first_or_404()
    if not _admin_scope_allows_member(member): abort(404)
    _audit("consultation carte","adhésion",member.id,member.member_number or member.reference)
    db.session.commit()
    photo_uri=None
    if member.photo_data and member.photo_mimetype in {"image/jpeg","image/png","image/webp"}:
        photo_uri="data:"+member.photo_mimetype+";base64,"+base64.b64encode(member.photo_data).decode("ascii")
    issued=ApplicationSetting.query.filter_by(key="card_issued_"+str(member.id)).first()
    office = PartyOfficial.query.filter_by(member_id=member.id,active=True).order_by(PartyOfficial.id.desc()).first()
    position = office.title if office else {"effectif":"Membre effectif", "fondateur":"Membre fondateur",
        "honneur":"Membre d’honneur", "sympathisant":"Membre sympathisant"}.get(member.category, "Membre")
    return render_template("member_card.html",member=member,photo_uri=photo_uri,
        doc=_document_settings(), position=position,issued_at=issued.value if issued else None,**_card_period(issued.value if issued else None))



def _member_qr_serializer():
    return URLSafeSerializer(app.config["SECRET_KEY"], salt="puna-member-card-v1")


@app.route("/membres/<reference>/qr.png")
@role_required("super_admin","secretariat","organisation")
def carte_membre_qr(reference):
    member=MembershipApplication.query.filter_by(reference=reference,status="approved").first_or_404()
    if not _admin_scope_allows_member(member): abort(404)
    token=_member_qr_serializer().dumps({"reference":member.reference,"number":member.member_number})
    verification_url=url_for("verifier_carte_membre",token=token,_external=True)
    qr=qrcode.QRCode(version=None,error_correction=qrcode.constants.ERROR_CORRECT_M,box_size=7,border=4)
    qr.add_data(verification_url); qr.make(fit=True)
    image=qr.make_image(fill_color="black",back_color="white")
    buffer=BytesIO(); image.save(buffer,format="PNG"); buffer.seek(0)
    return send_file(buffer,mimetype="image/png",download_name="puna-carte-verification.png")


@app.route("/verification-carte/<token>")
def verifier_carte_membre(token):
    try:
        payload=_member_qr_serializer().loads(token)
    except BadSignature:
        return render_template("card_verification.html",valid=False,member=None),400
    member=MembershipApplication.query.filter_by(reference=payload.get("reference"),status="approved").first()
    if not member or not member.member_number or member.member_number != payload.get("number"):
        return render_template("card_verification.html",valid=False,member=None),404
    issued=ApplicationSetting.query.filter_by(key="card_issued_"+str(member.id)).first()
    return render_template("card_verification.html",valid=True,member=member,
                           **(_card_period(issued.value) if issued else {}))


@app.route("/suivi", methods=["GET","POST"])
def suivi_demande():
    application=None
    if request.method=="POST":
        reference=request.form.get("reference","").strip().upper()
        phone=request.form.get("phone","").strip()
        if reference and phone:
            application=MembershipApplication.query.filter_by(reference=reference,phone=phone).first()
        if not application:
            flash("Aucun dossier correspondant. Vérifiez la référence et le numéro de téléphone utilisés lors de la demande.","error")
    return render_template("tracking.html",application=application)



@app.route("/membres/adhesion-locale", methods=["GET","POST"])
@role_required("super_admin","secretariat","organisation")
def local_membership():
    scope=_admin_scope_record()
    if scope and scope.scope_type!="national":
        abort(403)  # Le formulaire local ne garantit pas encore un rattachement territorial fiable.
    return _membership_submission(local_mode=True)


def _next_member_number(year=None):
    """Retourne le prochain numéro libre pour l'année, sans se baser sur l'ID du dossier."""
    year = year or datetime.now(timezone.utc).year
    prefix = f"PUNA-M-{year}-"
    rows = MembershipApplication.query.filter(
        MembershipApplication.member_number.like(prefix + "%")
    ).with_entities(MembershipApplication.member_number).all()
    used = set()
    for (number,) in rows:
        try:
            used.add(int(number.rsplit("-", 1)[1]))
        except (TypeError, ValueError, IndexError):
            continue
    next_number = max(used, default=0) + 1
    while next_number in used:
        next_number += 1
    return f"{prefix}{next_number:06d}"


@app.route("/membres/actions-groupees", methods=["POST"])
@role_required("super_admin","secretariat","organisation")
def bulk_membership_actions():
    action=request.form.get("action","")
    raw_ids=request.form.getlist("member_ids")
    ids=[]
    for value in raw_ids:
        try:
            item_id=int(value)
            if item_id>0 and item_id not in ids: ids.append(item_id)
        except (TypeError,ValueError):
            continue
    if not ids:
        flash("Sélectionnez au moins un dossier avant de continuer.","error")
        return redirect(url_for("gestion_membres"))
    members=_admin_scope_member_query(MembershipApplication.query.filter(MembershipApplication.id.in_(ids))).order_by(MembershipApplication.id.asc()).all()
    if len(members)!=len(ids):
        abort(404)
    now=datetime.now(timezone.utc)
    if action=="approve_pending":
        pending=[m for m in members if m.status=="pending"]
        if not pending:
            flash("Aucune demande en attente dans votre sélection.","warning")
            return redirect(url_for("gestion_membres"))
        prepared=[]
        for member in pending:
            member.status="approved"
            member.review_note=""
            member.reviewed_at=now
            if not member.member_number:
                member.member_number=_next_member_number(now.year)
            db.session.flush()
            account,temporary_password=_member_account_for(member,create=True,with_password=True)
            prepared.append((member,account,temporary_password))
            _audit("validation groupée adhésion","adhésion",member.id,
                   f"{member.reference} · numéro {member.member_number}")
        db.session.commit()
        sent_count=0
        failed_count=0
        for member,account,temporary_password in prepared:
            sent=_send_member_welcome_email(member,account,temporary_password)
            sent_count += 1 if sent else 0
            failed_count += 0 if sent else 1
        flash(
            f"{len(prepared)} demande(s) validée(s) en lot. "
            f"{sent_count} e-mail(s) de bienvenue avec fiche PDF transmis. "
            f"{failed_count} échec(s) d’envoi : vérifiez la configuration SMTP et les journaux Railway.",
            "success" if failed_count == 0 else "warning"
        )
    elif action=="reserve_numbers":
        eligible=[m for m in members if m.status=="approved" and not m.member_number]
        if not eligible:
            flash("Aucun membre validé sans numéro dans votre sélection. Les numéros existants ont été conservés.","warning")
            return redirect(url_for("gestion_membres"))
        year=now.year
        prefix=f"PUNA-M-{year}-"
        existing=MembershipApplication.query.filter(MembershipApplication.member_number.like(prefix+"%")).with_entities(MembershipApplication.member_number).all()
        used=set()
        for (number,) in existing:
            try: used.add(int(number.rsplit("-",1)[1]))
            except (TypeError,ValueError,IndexError): pass
        next_number=max(used,default=0)+1
        for member in eligible:
            while next_number in used: next_number+=1
            member.member_number=f"{prefix}{next_number:06d}"
            used.add(next_number)
            next_number+=1
            _audit("réservation numéro membre","adhésion",member.id,
                   f"{member.reference} · numéro réservé {member.member_number}")
        db.session.commit()
        flash(f"{len(eligible)} numéro(s) de membre réservé(s) pour les adhésions déjà validées. Les dossiers et les cartes existantes n’ont pas été modifiés.","success")
    else:
        flash("Action groupée non reconnue.","error")
    return redirect(url_for("gestion_membres"))


@app.route("/membres", methods=["GET","POST"])
@role_required("super_admin","secretariat","organisation")
def gestion_membres():
    if request.method=="POST":
        ref=request.form.get("reference","").strip().upper()
        action=request.form.get("action","")
        member=MembershipApplication.query.filter_by(reference=ref).first_or_404()
        if not _admin_scope_allows_member(member): abort(404)
        if action=="approve":
            member.status="approved"
            if not member.member_number:
                member.member_number=_next_member_number()
            member.review_note=""
            db.session.flush()
            account, temporary_password = _member_account_for(member, create=True, with_password=True)
            # L’envoi est effectué après validation et commit, avec la même logique
            # que lors d’une validation groupée.
            welcome_sent = _send_member_welcome_email(member, account, temporary_password)
            if welcome_sent:
                flash(
                    "Adhésion validée. Le message de bienvenue, les informations d’accès "
                    "et la fiche PDF ont été transmis via les canaux disponibles (e-mail, SMS, WhatsApp).",
                    "success"
                )
            else:
                flash(
                    "Adhésion validée, mais l’e-mail de bienvenue n’a pas pu être envoyé. "
                    "Vérifiez les coordonnées du membre, les paramètres Brevo SMS/WhatsApp et les journaux Railway.",
                    "warning"
                )
        elif action=="reject":
            note=request.form.get("review_note","").strip()[:500]
            if not note:
                flash("Ajoutez un motif avant de rejeter le dossier.","error")
                return redirect(url_for("gestion_membres"))
            member.status="rejected"
            member.review_note=note
            flash("Décision enregistrée.","success")
        else:
            flash("Action non reconnue.","error")
            return redirect(url_for("gestion_membres"))
        member.reviewed_at=datetime.now(timezone.utc)
        _audit("validation adhésion" if action=="approve" else "rejet adhésion","adhésion",member.id,
               f"{member.reference} · statut {member.status}")
        db.session.commit()
        if action == "reject":
            _send_member_email(member.email, "PUNA DIGITAL - Décision sur votre demande d’adhésion",
                f"Bonjour {member.first_name},\\nVotre demande n’a pas été retenue. Motif : {member.review_note or 'Veuillez contacter le secrétariat.'}",
                f"Decision-{member.reference}.pdf",
                _pdf_document("DÉCISION SUR LA DEMANDE D’ADHÉSION", [("Référence",member.reference),("Nom",f"{member.last_name} {member.first_name}"),("Décision","Rejetée"),("Motif",member.review_note)]))
        return redirect(url_for("gestion_membres"))
    origin_filter=request.args.get("origin_province","").strip()
    origin_territory_filter=request.args.get("origin_territory","").strip()
    origin_commune_filter=request.args.get("origin_commune","").strip()
    residence_filter=request.args.get("residence_province","").strip()
    territory_filter=request.args.get("residence_territory","").strip()
    commune_filter=request.args.get("residence_commune","").strip()
    status_filter=request.args.get("status","").strip().lower()
    query=_admin_scope_member_query()
    if request.args.get("reference"):
        query=query.filter_by(reference=request.args["reference"][:24])
    if status_filter in {"pending","approved","rejected"}:
        query=query.filter(MembershipApplication.status==status_filter)
    if origin_filter: query=query.filter(MembershipApplication.origin_province==origin_filter)
    if origin_territory_filter: query=query.filter(MembershipApplication.origin_territory==origin_territory_filter)
    if origin_commune_filter: query=query.filter(MembershipApplication.origin_commune==origin_commune_filter)
    if residence_filter: query=query.filter(MembershipApplication.province==residence_filter)
    if territory_filter: query=query.filter(db.or_(MembershipApplication.current_territory==territory_filter,MembershipApplication.territory==territory_filter))
    if commune_filter: query=query.filter(MembershipApplication.current_commune==commune_filter)
    applications=query.order_by(MembershipApplication.created_at.desc()).limit(500).all()
    geo_data=json.load(open(os.path.join(app.root_path,"static","data","rdc-administrative.json"),encoding="utf-8"))
    origin_query=_admin_scope_member_query(MembershipApplication.query)
    residence_query=_admin_scope_member_query(MembershipApplication.query)
    origin_pockets=origin_query.with_entities(MembershipApplication.origin_province,db.func.count(MembershipApplication.id)).filter(MembershipApplication.origin_province.isnot(None),MembershipApplication.origin_province!="").group_by(MembershipApplication.origin_province).all()
    residence_pockets=residence_query.with_entities(MembershipApplication.province,db.func.count(MembershipApplication.id)).group_by(MembershipApplication.province).all()
    origin_counts={name:count for name,count in origin_pockets}
    residence_counts={name:count for name,count in residence_pockets}
    references=[item.reference for item in applications]
    accounts=MemberAccount.query.filter(MemberAccount.member_reference.in_(references)).all() if references else []
    now=datetime.now(timezone.utc)
    presence_by_reference={}
    for account in accounts:
        seen=account.last_seen_at
        if seen and seen.tzinfo is None:
            seen=seen.replace(tzinfo=timezone.utc)
        presence_by_reference[account.member_reference]=bool(seen and (now-seen).total_seconds() <= 120)
    return render_template("members_admin.html",applications=applications,presence_by_reference=presence_by_reference,
        provinces=[p["name"] for p in geo_data.get("provinces",[])],
        origin_filter=origin_filter,origin_territory_filter=origin_territory_filter,origin_commune_filter=origin_commune_filter,
        residence_filter=residence_filter,territory_filter=territory_filter,commune_filter=commune_filter,
        origin_counts=origin_counts,residence_counts=residence_counts)

@app.route("/cotisation", methods=["GET","POST"])
def cotisation():
    if request.method=="POST":
        member_ref=request.form.get("member_reference","").strip().upper()
        currency=request.form.get("currency","").upper()
        method=request.form.get("method","").strip()
        phone=request.form.get("payer_phone","").strip()
        try: amount=Decimal(request.form.get("amount","0").replace(",",".")).quantize(Decimal("0.01"))
        except (InvalidOperation,TypeError): amount=Decimal("0")
        if (not member_ref or len(phone)>40 or not phone or not amount.is_finite()
            or amount<=0 or amount>Decimal("9999999999.99") or currency not in {"USD","CDF"}
            or method not in {"mpesa","airtel_money","orange_money","bank","card"}):
            flash("Vérifiez la référence, le montant et le moyen de paiement.","error")
            return render_template("cotisation.html",sandbox_mode=_malipo_enabled() and _malipo_is_sandbox(),malipo_enabled=_malipo_enabled()),400
        if method=="card" and (currency!="USD" or amount!=amount.to_integral_value()):
            flash("Pour Visa ou Mastercard, choisissez USD et un montant entier.","error")
            return render_template("cotisation.html",sandbox_mode=_malipo_enabled() and _malipo_is_sandbox(),malipo_enabled=_malipo_enabled()),400
        if method in {"mpesa","airtel_money","orange_money","card"} and amount>Decimal("1000000"):
            flash("Le montant dépasse la limite actuellement acceptée par la passerelle.","error")
            return render_template("cotisation.html",sandbox_mode=_malipo_enabled() and _malipo_is_sandbox(),malipo_enabled=_malipo_enabled()),400
        if method in {"mpesa","airtel_money","orange_money"}:
            digits="".join(ch for ch in phone if ch.isdigit())
            if not phone.startswith("+243") or len(digits) not in (12,13):
                flash("Pour Mobile Money, indiquez un numéro congolais au format +243…","error")
                return render_template("cotisation.html",sandbox_mode=_malipo_enabled() and _malipo_is_sandbox(),malipo_enabled=_malipo_enabled()),400
        member=MembershipApplication.query.filter_by(reference=member_ref,status="approved").first()
        if not member:
            flash("Référence inconnue ou adhésion non encore validée. Contactez le secrétariat.","error")
            return render_template("cotisation.html",sandbox_mode=_malipo_enabled() and _malipo_is_sandbox(),malipo_enabled=_malipo_enabled()),400
        sandbox = _malipo_enabled() and _malipo_is_sandbox() and method in {"mpesa","airtel_money","orange_money","card"}
        if sandbox and not (session.get("admin_authenticated") and _module_access("finances")):
            flash("Le paiement en ligne est en test et réservé au service financier. Aucun débit réel ne peut être effectué.","warning")
            return render_template("cotisation.html",sandbox_mode=_malipo_enabled() and _malipo_is_sandbox(),malipo_enabled=_malipo_enabled()),403
        dues_period=datetime.now(timezone.utc).strftime("%Y-%m")
        dues_key="dues_period_"+str(member.id)+"_"+dues_period
        if not sandbox and ApplicationSetting.query.filter_by(key=dues_key).first():
            flash("La cotisation de "+dues_period+" est déjà enregistrée ou en attente de confirmation. Contactez le service financier.","warning")
            return render_template("cotisation.html",sandbox_mode=_malipo_enabled() and _malipo_is_sandbox(),malipo_enabled=_malipo_enabled(),dues_period=dues_period),409
        ref="PAY-"+secrets.token_hex(5).upper()
        db.session.add(ContributionRequest(reference=ref,member_reference=member_ref,amount=amount,
            currency=currency,method=method,payer_phone=phone,status="test_pending" if sandbox else "pending"))
        if not sandbox:
            db.session.add(ApplicationSetting(key=dues_key,value="pending:"+ref))
        db.session.commit()
        return render_template("cotisation_confirmation.html",reference=ref,method=method,
            malipo_enabled=_malipo_enabled(),sandbox=sandbox)
    return render_template("cotisation.html",sandbox_mode=_malipo_enabled() and _malipo_is_sandbox(),malipo_enabled=_malipo_enabled())


from threading import Lock
from collections import deque

_general_lock = Lock()
_general_calls = deque()


def _general_question(question):
    """Only the explicitly submitted general question leaves the application."""
    import time
    key=os.getenv("OPENAI_API_KEY","").strip()
    if not key:
        return jsonify(error="Le service de questions générales n’est pas configuré. La recherche PUNA reste disponible."),503
    if re.search(r"(?i)([\w.+-]+@[\w.-]+|PUNA-[\w-]+|\d{8,}|mot de passe\s*[:=])",question):
        return jsonify(error="Retirez les identifiants et coordonnées ou choisissez la recherche PUNA."),400
    now=time.monotonic()
    remote=request.remote_addr or ""
    with _general_lock:
        while _general_calls and now-_general_calls[0][0]>3600:
            _general_calls.popleft()
        if len(_general_calls)>=90 or sum(1 for t,ip in _general_calls if ip==remote and now-t<60)>=6:
            return jsonify(error="Limite temporaire des questions générales atteinte. La recherche PUNA reste disponible."),429
        _general_calls.append((now,remote))
    body={"model":os.getenv("OPENAI_MODEL") or "gpt-4.1-mini","store":False,
          "instructions":"Réponds clairement dans la langue de la question. Tu ne représentes pas le parti. Tu ne peux ni consulter ni modifier les dossiers de PUNA. Pour une information officielle, oriente vers la recherche PUNA. Indique les incertitudes et ne fabrique pas de sources.",
          "input":question,"max_output_tokens":600}
    req=urllib.request.Request("https://api.openai.com/v1/responses",data=json.dumps(body).encode(),
                               headers={"Content-Type":"application/json","Authorization":"Bearer "+key})
    try:
        with urllib.request.urlopen(req,timeout=14) as reply:
            data=json.load(reply)
        result="\n".join(c["text"] for entry in data.get("output",[]) if entry.get("type")=="message"
                        for c in entry.get("content",[]) if c.get("type")=="output_text")
        if result.strip():
            return jsonify(answer=result,sources=[],mode="general")
    except (OSError,ValueError,KeyError,TypeError):
        app.logger.warning("Assistant général indisponible")
    return jsonify(error="Réponse IA indisponible pour le moment. Utilisez la recherche PUNA ou réessayez."),503


def _public_guidance(question, norm):
    terms=set(re.findall(r"[a-z0-9]{3,}",question))-set("bonjour bonsoir salut merci comment quelle quel quelles quels est les des une qui du dans vous pour sur mon voir avec parti puna sont ou trouver recherche cherche pouvez moi donne".split())
    if terms & {"carte","cartes","badge","validite","delivrance"}:
        return "La carte est valable un an à compter de la première demande d’impression. Une réimpression conserve les dates. Scannez le QR du verso pour contrôler la période de validité.",[{"title":"Suivre mon adhésion","url":"/suivi"}]
    if terms & {"siege","adresse","contact","telephone"}:
        values={s.key:s.value for s in ApplicationSetting.query.filter(ApplicationSetting.key.in_(["contact_address","contact_phone","contact_email","sg_address"]))}
        return " · ".join(filter(None,[values.get("contact_address") or values.get("sg_address") or DOCUMENT_DEFAULTS["sg_address"],values.get("contact_phone"),values.get("contact_email")])),[{"title":"Contact","url":"/#contact"}]
    if not terms:
        return None
    profiles=[]
    for person in PartyOfficial.query.filter_by(active=True).with_entities(PartyOfficial.id,PartyOfficial.title,PartyOfficial.full_name):
        score=len(terms & set(re.findall(r"[a-z0-9]+",norm(person.title+" "+person.full_name))))
        if score:
            profiles.append((score,person))
    if profiles and (max(v for v,_ in profiles)>1 or terms & {"fondateur","secretaire","president","autorite"} or any(terms & set(norm(p.full_name).split()) for _,p in profiles)):
        people=[p for score,p in profiles if score==max(v for v,_ in profiles)][:4]
        return "\n".join(p.full_name+" — "+p.title for p in people),[{"title":p.full_name,"type":p.title,"url":url_for("public_official_detail",official_id=p.id)} for p in people]
    if terms & {"video","videos","galerie","photo","photos","medias"} and _public_media_query().first():
        return "Les photographies et vidéos publiées sont regroupées dans la galerie.",[{"title":"Galerie du PUNA","url":"/#medias"}]
    if terms & {"agenda","evenement","evenements","activites","reunions"}:
        return "Consultez les activités programmées et les archives du parti.",[{"title":"Agenda","url":"/#agenda"},{"title":"Archives","url":url_for("public_events_archive")}]
    matches=[]
    for article in PUNA_PRESS_ITEMS:
        score=len(terms & set(re.findall(r"[a-z0-9]+",norm(article["title"]+" "+article["summary"]))))
        if score or terms & {"presse","articles"}:
            matches.append((score,article))
    if matches and (max(v for v,_ in matches)>=2 or terms & {"presse","articles","conclave","kwilu","bandundu","engulu"}):
        article=max(matches,key=lambda x:x[0])[1]
        return article["source"]+" · "+article["date"]+"\n"+article["summary"],[{"title":article["title"],"url":"/#a-la-une"}]
    return None


@app.route("/api/assistant", methods=["POST"])
@csrf.exempt
def intelligent_assistant_api():
    """Recherche PUNA et mode général sur demande."""
    import time
    import unicodedata

    payload=request.get_json(silent=True) or {}
    if not isinstance(payload,dict): return jsonify(error="Requête invalide."),400
    question=str(payload.get("message") or "").strip()[:1600]
    if len(question)<2:
        return jsonify({"error":"Écrivez une question plus précise."}),400

    # Pas de verrouillage par session : l'utilisateur peut poser plusieurs questions
    # successives sans recevoir un faux 429. La protection anti-double-clic est côté interface.

    def norm(value):
        value=unicodedata.normalize("NFKD",str(value or "").casefold())
        return "".join(ch for ch in value if not unicodedata.combining(ch))

    if payload.get("mode")=="general":
        return _general_question(question)
    if payload.get("mode")=="gestion":
        return dashboard_search_api()
    q=norm(question)
    match=_public_guidance(q,norm)
    if match:
        return jsonify(answer=match[0],sources=match[1],mode="public")
    words=[w for w in re.findall(r"[a-z0-9]{3,}",q)
           if w not in {"bonjour","comment","pourquoi","estce","avec","dans","pour","quoi","quel","quelle","quels","quelles","vous","nous","faire","etre","avoir","monde","parti","puna"}]
    answer=""
    sources=[]

    if q.strip(" !,.?") in ("bonjour","bonsoir","salut","hello","mbote","merci"):
        answer="Bonjour et bienvenue sur PUNA DIGITAL, la plateforme numérique du Parti de l’Unité Nationale. Je peux vous orienter sur l’adhésion, les cotisations, les actualités et les documents publics. Que souhaitez-vous savoir ?"
    elif any(x in q for x in ("qui es tu","qui etes vous","ton role","votre role","assistant")):
        answer="Je suis l’assistant de PUNA DIGITAL. La recherche PUNA utilise les contenus du site. Le mode général transmet votre question à OpenAI. Je peux expliquer les démarches et retrouver les informations publiées sur la plateforme. Pour une décision officielle ou une information non publiée, veuillez contacter le Secrétariat général."
    elif any(x in q for x in ("adhesion","adherer","devenir membre","inscription","inscrire")) or q=="membre":
        answer="Pour demander votre adhésion au Parti de l’Unité Nationale, ouvrez le formulaire, remplissez les informations demandées et envoyez votre demande. Conservez la référence communiquée pour le suivi. L’envoi du formulaire ne signifie pas que l’adhésion est déjà approuvée."
        sources.append({"title":"Formulaire de demande d’adhésion","type":"Démarche en ligne","url":"/adhesion","excerpt":"Remplir et envoyer une demande d’adhésion."})
    elif any(x in q for x in ("cotisation","cotiser","payer","paiement","contribution","frais")):
        answer="Pour effectuer une cotisation, consultez la rubrique dédiée et suivez les instructions affichées. Vérifiez le montant, la devise et le moyen de paiement avant de confirmer. Ne communiquez jamais votre code secret Mobile Money. Un paiement est confirmé uniquement lorsque la plateforme affiche une confirmation."
        sources.append({"title":"Espace des cotisations","type":"Paiement et contribution","url":"/cotisation","excerpt":"Consulter les modalités et suivre les instructions de cotisation."})
    elif any(x in q for x in ("carte de membre","carte membre","badge","carte")):
        answer="La carte de membre est liée au dossier d’adhésion. Après validation officielle de l’adhésion et attribution d’un numéro de membre, les informations de carte peuvent être consultées selon les droits du compte. Une demande en attente ne constitue pas une carte validée."
    elif any(x in q for x in ("mot de passe","connexion","connecter","compte","session")):
        answer="Pour accéder à votre espace, utilisez la rubrique de connexion correspondante. Si votre session a expiré, reconnectez-vous. Ne partagez jamais votre mot de passe ni un code de validation. Pour un problème persistant, contactez le support ou le Secrétariat général."
    elif any(x in q for x in ("structure","organisation","province","federation","comite")):
        answer="Le Parti de l’Unité Nationale s’organise à travers des structures nationales et territoriales prévues par ses textes. Les responsables et implantations doivent être confirmés à partir des informations officiellement publiées. Pour une confirmation institutionnelle, consultez les documents officiels disponibles ou contactez le Secrétariat général."
    elif any(x in q for x in ("responsable","dirigeant","president","fondateur","autorite morale","secretaire general")):
        answer="Pour éviter de communiquer une information non vérifiée, je ne vais pas inventer le nom ou la fonction d’un responsable. Consultez les communications officielles du Parti de l’Unité Nationale ou adressez-vous au Secrétariat général."
    elif any(x in q for x in ("plateforme","sert cette plateforme","a quoi sert","utilite du site","objectif du site","but du site","mission du site","puna digital","site internet","site web")):
        answer="PUNA DIGITAL est la plateforme numérique institutionnelle du Parti de l’Unité Nationale (PUNA), en République démocratique du Congo. Elle sert à présenter l’identité du parti, ses textes de référence, son organisation, ses structures et ses activités. Elle permet également au public de consulter les informations et actualités publiées, de découvrir les documents publics, d’introduire une demande d’adhésion et de consulter les modalités de cotisation. Les informations officielles et les responsabilités sont publiées après vérification et validation par le parti."
        sources.extend([
            {"title":"Accueil institutionnel PUNA DIGITAL","type":"Présentation du parti","url":"/","excerpt":"Identité institutionnelle, organisation, informations et activités du PUNA."},
            {"title":"Demande d’adhésion","type":"Service en ligne","url":"/adhesion","excerpt":"Introduire une demande pour devenir membre du PUNA."},
            {"title":"Cotisations","type":"Service en ligne","url":"/cotisation","excerpt":"Consulter les modalités de cotisation."},
            {"title":"Actualités","type":"Informations publiées","url":"/actualites","excerpt":"Consulter les communications et actualités du parti."},
            {"title":"Documents publics","type":"Bibliothèque documentaire","url":"/documents","excerpt":"Consulter les textes et documents publics disponibles."}
        ])
    elif any(x in q for x in ("lingala","translate","traduction","english","anglais")):
        answer="Je peux fournir des indications simples en français et aider avec des formulations courtes en lingala ou en anglais. Pour les textes officiels du parti, la version publiée et validée doit rester la référence."
    elif any(x in q for x in ("aide","aider","utiliser le site","navigation","fonctionnement")):
        answer="Je peux vous guider vers les principales rubriques de PUNA DIGITAL : adhésion, cotisations, actualités et documents publics. Choisissez une ressource ci-dessous."
        sources.extend([{"title":"Adhésion","type":"Formulaire","url":"/adhesion"},{"title":"Cotisations","type":"Espace de cotisation","url":"/cotisation"},{"title":"Actualités","type":"Publications officielles","url":"/actualites"},{"title":"Documents publics","type":"Bibliothèque documentaire","url":"/documents"}])
    
    # Recherche locale dans les seules données destinées au public.
    # Les dossiers individuels, paiements, responsables internes et données administratives ne sont jamais exposés.
    if words and not answer:
        terms=words[:6]
        try:
            news_filters=[]
            for term in terms:
                like="%"+term.replace("%","\\%").replace("_","\\_")+"%"
                news_filters.extend([PartyNews.title.ilike(like),PartyNews.summary.ilike(like),PartyNews.content.ilike(like)])
            news=_illustrated_news().filter(db.or_(*news_filters)).order_by(
                PartyNews.published_at.desc().nullslast(),PartyNews.created_at.desc()).limit(4).all()
            for item in news:
                sources.append({"title":item.title,"type":"Actualité officielle","url":"/actualites/"+str(item.id),
                    "excerpt":(item.summary or item.content or "")[:260]})

            doc_filters=[]
            for term in terms:
                like="%"+term.replace("%","\\%").replace("_","\\_")+"%"
                doc_filters.extend([PartyDocument.title.ilike(like),PartyDocument.category.ilike(like),
                    PartyDocument.description.ilike(like),PartyDocument.filename.ilike(like)])
            docs=PartyDocument.query.filter(PartyDocument.is_public.is_(True),db.or_(*doc_filters)).order_by(
                PartyDocument.uploaded_at.desc()).limit(4).all()
            for item in docs:
                sources.append({"title":item.title,"type":"Document public · "+item.category,
                    "url":"/documents/public/"+str(item.id)+"/telecharger","excerpt":item.description or "Document officiel disponible."})
        except Exception:
            app.logger.exception("Recherche locale de l'assistant PUNA impossible.")
            db.session.rollback()

    if not answer and sources:
        answer="Voici les informations publiques trouvées sur PUNA DIGITAL pour votre question. Consultez les sources ci-dessous pour lire les détails complets."
    elif not answer:
        answer="Je n’ai pas trouvé de réponse vérifiable dans les informations publiques actuellement disponibles. Essayez avec un mot-clé plus précis ou consultez les rubriques Adhésion (/adhesion), Cotisation (/cotisation), Actualités (/actualites). Pour une décision ou une information officielle non publiée, contactez le Secrétariat général."

    for src in sources:
        src["url"]={"/actualites":"/#actualites","/documents":"/#documents","/responsables":"/#representants"}.get(src["url"],src["url"])
    if not sources and "pas trouvé" in answer:
        answer+=" Pour une question sans rapport avec le site, sélectionnez le mode général."
    return jsonify({"answer":answer,"sources":sources,"mode":"local_free","provider":"local_database"})
    
@app.route("/api/gestion/recherche", methods=["POST"])
@csrf.exempt
@admin_required
def dashboard_search_api():
    payload=request.get_json(silent=True) or {}
    if not isinstance(payload,dict): return jsonify(error="Requête invalide."),400
    query=str(payload.get("query") or payload.get("message") or "").strip()[:120]
    mode=str(payload.get("mode") or "quick").strip().lower()
    if len(query)<2:
        return jsonify({"results":[],"answer":"Saisissez au moins deux caractères."})
    like="%"+query.replace("%","\\%").replace("_","\\_")+"%"
    results=[]
    can_search=_module_access
    def add(items,kind,url,title_fn,detail_fn,limit=8):
        for item in items[:limit]:
            results.append({"type":kind,"title":str(title_fn(item))[:180],"detail":str(detail_fn(item))[:220],"url":url(item) if callable(url) else url})
    q=query.casefold()
    for key,label,endpoint in [("membres","Membres et adhésions","gestion_membres"),
            ("structures","Structures","structures_module"),("responsables","Responsables","responsables_module"),
            ("medias","Médias et galerie","manage_media"),("actualites","Actualités et publications","actualites_module"),
            ("activites","Agenda et activités","activites_module"),("documents","Documents","documents_module"),
            ("inventaire","Inventaire et patrimoine","manage_inventory"),("finances","Cotisations et reçus","manage_contributions")]:
        if any(w in label.casefold() for w in q.split() if len(w)>2) and can_search(key):
            results.append({"type":"Module","title":label,"url":url_for(endpoint),"detail":"Ouvrir la rubrique"})
    if can_search("membres"):
        fields=[MembershipApplication.first_name,MembershipApplication.last_name,MembershipApplication.post_nom,
            MembershipApplication.reference,MembershipApplication.member_number,MembershipApplication.email,
            MembershipApplication.phone,MembershipApplication.province,MembershipApplication.city,
            MembershipApplication.category,MembershipApplication.status,MembershipApplication.federation,
            MembershipApplication.current_commune,MembershipApplication.current_locality,
            MembershipApplication.origin_province,MembershipApplication.origin_territory]
        terms=[word for word in query.split() if word.casefold() not in {"dossier","chercher","membre","carte","de","du","la","le","trouver","recherche","afficher","pour"}][:8]
        rows=_admin_scope_member_query().filter(*[db.or_(*[f.icontains(term,autoescape=True) for f in fields]) for term in (terms or [query])]).order_by(MembershipApplication.created_at.desc()).limit(12).all()
        add(rows,"Membre",lambda x:url_for("gestion_membres",reference=x.reference),lambda x:" ".join(z for z in [x.first_name,x.post_nom,x.last_name] if z),
            lambda x:f"{x.member_number or x.reference} · {x.status} · {x.province or x.city}")
        if any(k in q for k in ("carte","cartes","card","badge")):
            issued=_admin_scope_member_query().filter(MembershipApplication.status=="approved",
                MembershipApplication.member_number.isnot(None)).order_by(MembershipApplication.created_at.desc()).limit(8).all()
            for x in ([m for m in rows if m.status=="approved"] if terms else issued):
                results.append({"type":"Carte de membre","title":f"Carte de {x.first_name} {x.last_name}",
                    "detail":f"Numéro {x.member_number} · ouvrir la carte","url":f"/membres/{x.reference}/carte"})
    if can_search("structures"):
        rows=OrganizationalUnit.query.filter(OrganizationalUnit.active.is_(True),db.or_(
            OrganizationalUnit.name.ilike(like),OrganizationalUnit.level.ilike(like),OrganizationalUnit.province.ilike(like),
            OrganizationalUnit.location.ilike(like),OrganizationalUnit.description.ilike(like))).order_by(OrganizationalUnit.name.asc()).limit(10).all()
        add([x for x in rows if _admin_scope_allows_unit(x.id)],"Structure","/structures",lambda x:x.name,lambda x:f"{x.level} · {x.province or x.location or 'Localisation non précisée'}")
    if can_search("responsables"):
        rows=PartyOfficial.query.filter(PartyOfficial.active.is_(True),db.or_(
            PartyOfficial.full_name.ilike(like),PartyOfficial.title.ilike(like),PartyOfficial.biography.ilike(like))).limit(10).all()
        add([x for x in rows if _admin_scope_allows_unit(x.unit_id) or (x.member and _admin_scope_allows_member(x.member))],"Responsable","/responsables",lambda x:x.full_name,lambda x:x.title)
    if can_search("activites"):
        rows=PartyEvent.query.filter(db.or_(PartyEvent.title.ilike(like),PartyEvent.category.ilike(like),
            PartyEvent.description.ilike(like),PartyEvent.location.ilike(like),PartyEvent.status.ilike(like))).order_by(PartyEvent.starts_at.desc()).limit(10).all()
        add(rows,"Activité","/activites",lambda x:x.title,lambda x:f"{x.starts_at.strftime('%d/%m/%Y %H:%M')} · {x.location or 'Lieu à préciser'}")
    if can_search("actualites"):
        rows=PartyNews.query.filter(db.or_(PartyNews.title.ilike(like),PartyNews.summary.ilike(like),
            PartyNews.content.ilike(like),PartyNews.category.ilike(like))).order_by(PartyNews.created_at.desc()).limit(10).all()
        add(rows,"Actualité","/actualites",lambda x:x.title,lambda x:"Publiée" if x.is_published else "Brouillon")
    if _admin_has_permission("publications.read") and can_search("actualites"):
        pubs=MemberPublication.query.filter(db.or_(MemberPublication.title.ilike(like),MemberPublication.content.ilike(like),
            MemberPublication.category.ilike(like))).order_by(MemberPublication.published_at.desc()).limit(6).all()
        add(pubs,"Publication espace membre","/publications-membres",lambda x:x.title,lambda x:f"{x.category} · {'Publiée' if x.is_published else 'Brouillon'}")
    if can_search("documents"):
        rows=PartyDocument.query.filter(db.or_(PartyDocument.title.ilike(like),PartyDocument.category.ilike(like),
            PartyDocument.description.ilike(like),PartyDocument.filename.ilike(like))).order_by(PartyDocument.uploaded_at.desc()).limit(10).all()
        add(rows,"Document","/documents",lambda x:x.title,lambda x:f"{x.category} · {x.filename}")
    if can_search("medias"):
        media=PartyMedia.query.filter(PartyMedia.is_archived.is_(False),db.or_(PartyMedia.title.ilike(like),
            PartyMedia.description.ilike(like),PartyMedia.album.ilike(like),PartyMedia.filename.ilike(like))).order_by(PartyMedia.uploaded_at.desc()).limit(6).all()
        add(media,"Média / Galerie","/gestion/medias",lambda x:x.title,lambda x:f"{x.album} · {x.media_type}")
    if can_search("finances"):
        rows=ContributionRequest.query.filter(db.or_(ContributionRequest.reference.ilike(like),
            ContributionRequest.member_reference.ilike(like),ContributionRequest.status.ilike(like),
            ContributionRequest.method.ilike(like))).order_by(ContributionRequest.created_at.desc()).limit(8).all()
        add(rows,"Cotisation","/finances/cotisations",lambda x:x.reference,lambda x:f"{x.amount} {x.currency} · {x.status}")
        rows=FinanceEntry.query.filter(db.or_(FinanceEntry.category.ilike(like),FinanceEntry.description.ilike(like),
            FinanceEntry.reference.ilike(like),FinanceEntry.counterparty_name.ilike(like),
            FinanceEntry.payment_method.ilike(like))).order_by(FinanceEntry.occurred_at.desc()).limit(8).all()
        add(rows,"Opération financière","/finances",lambda x:x.category,lambda x:f"{x.amount} {x.currency} · {x.description[:90]}")
        rows=GatewayTransaction.query.filter(db.or_(GatewayTransaction.provider.ilike(like),
            GatewayTransaction.network.ilike(like),GatewayTransaction.status.ilike(like),
            GatewayTransaction.provider_charge_id.ilike(like))).order_by(GatewayTransaction.created_at.desc()).limit(6).all()
        add(rows,"Transaction de paiement","/finances/cotisations",lambda x:f"Transaction {x.provider}",
            lambda x:f"{x.network} · {x.status} · {x.currency}")
    if can_search("inventaire"):
        rows=InventoryItem.query.filter(InventoryItem.is_archived.is_(False),db.or_(
            InventoryItem.asset_code.ilike(like),InventoryItem.name.ilike(like),InventoryItem.category.ilike(like),
            InventoryItem.location.ilike(like),InventoryItem.province.ilike(like),InventoryItem.custodian.ilike(like),
            InventoryItem.notes.ilike(like))).order_by(InventoryItem.name.asc()).limit(8).all()
        add(rows,"Équipement / Inventaire","/gestion/inventaire",lambda x:x.name,lambda x:f"{x.asset_code} · {x.location} · Qté {x.quantity}")
    if any(k in q for k in ("carte","cartes","badge","modèle carte","modele carte")) and _admin_is_superuser():
        results.append({"type":"Configuration","title":"Paramètres des cartes de membre",
            "detail":"Cartes et reçus, signature et cachet du Secrétariat général","url":"/parametres/cartes"})
    unique=[]; seen=set()
    for item in results:
        key=(item["type"],item["title"],item["url"])
        if key not in seen:
            seen.add(key); unique.append(item)
    results=unique[:40]
    if mode=="quick":
        return jsonify({"results":results,"answer":"","total":len(unique)})
    counts={}
    for item in unique: counts[item["type"]]=counts.get(item["type"],0)+1
    if unique:
        summary=", ".join(f"{count} {kind.lower()}" for kind,count in counts.items())
        answer=f"Recherche approfondie terminée pour « {query} » : {len(unique)} résultat(s) trouvé(s) dans les modules auxquels votre rôle donne accès ({summary}). Les résultats ci-dessous ouvrent directement les fiches ou rubriques correspondantes."
    else:
        answer=f"Aucun enregistrement correspondant à « {query} » n’a été trouvé dans les modules accessibles à votre compte. Essayez un nom, une référence, un numéro de membre, un titre, une province ou une catégorie."
    if mode=="gestion":
        return jsonify(answer=answer,sources=[dict(r,excerpt=r["detail"]) for r in results[:8]])
    return jsonify({"results":results,"answer":answer,"suggestions":[],"total":len(unique)})

@app.route("/gestion")
@admin_required
def dashboard():
    members=_admin_scope_member_query()
    stats=[
      {"label":"Candidatures reçues","value":str(members.count()),"note":"Demandes enregistrées"},
      {"label":"Adhésions validées","value":str(members.filter_by(status="approved").count()),"note":"Adhésions validées"},
      {"label":"Dossiers en attente","value":str(members.filter_by(status="pending").count()),"note":"À examiner par le secrétariat"},
      {"label":"Demandes rejetées","value":str(members.filter_by(status="rejected").count()),"note":"Décisions enregistrées"},
      {"label":"Cotisations à vérifier","value":str(ContributionRequest.query.filter_by(status="pending").count()),"note":"Paiements en attente de confirmation"},
      {"label":"Structures enregistrées","value":str(OrganizationalUnit.query.count()),"note":"Unités de l’organisation"},
      {"label":"Responsables","value":str(PartyOfficial.query.filter_by(active=True).count()),"note":"Mandats actifs enregistrés"},
      {"label":"Activités planifiées","value":str(PartyEvent.query.count()),"note":"Réunions et événements"},
      {"label":"Actualités publiées","value":str(_illustrated_news().count()),"note":"Communications visibles"},
      {"label":"Documents institutionnels","value":str(PartyDocument.query.count()),"note":"Fichiers du référentiel"}]
    modules=[("account-tree","Structures","Organisation nationale et territoriale","structures"),("users","Membres","Dossiers, statuts et cartes de membre","membres"),("landmark","Responsables","Fonctions, mandats et représentation","responsables"),("calendar-days","Activités","Réunions, événements et calendrier","activites"),("newspaper","Actualités","Communiqués et publications","actualites"),("folder-open","Documents","Statuts, règlements et archives","documents"),("wallet","Finances","Recettes, dépenses et cotisations","finances"),("shield-check","Administration","Comptes, rôles et journal d’audit","administration")]
    month_labels=[]; month_counts=[]
    today=datetime.now(timezone.utc)
    for offset in range(5,-1,-1):
        year=today.year; month=today.month-offset
        while month<=0: year-=1; month+=12
        while month>12: year+=1; month-=12
        month_labels.append(f"{month:02d}/{year}")
        month_counts.append(members.filter(db.extract("year",MembershipApplication.created_at)==year,db.extract("month",MembershipApplication.created_at)==month).count())
    upcoming_events=PartyEvent.query.filter(PartyEvent.starts_at>=datetime.now(timezone.utc)).order_by(PartyEvent.starts_at.asc()).limit(5).all()
    recent_news=PartyNews.query.order_by(PartyNews.created_at.desc()).limit(5).all()
    finance_summary={}
    for currency in ("CDF","USD"):
        finance_summary[currency]={
          "income":float(db.session.query(db.func.coalesce(db.func.sum(FinanceEntry.amount),0)).filter_by(entry_type="income",currency=currency,voided_at=None).scalar() or 0),
          "expense":float(db.session.query(db.func.coalesce(db.func.sum(FinanceEntry.amount),0)).filter_by(entry_type="expense",currency=currency,voided_at=None).scalar() or 0)}
    # Même matrice d'habilitations pour les indicateurs et les modules du tableau de bord.
    stat_sections={"Candidatures reçues":"membres","Adhésions validées":"membres","Dossiers en attente":"membres",
        "Demandes rejetées":"membres","Cotisations à vérifier":"finances","Structures enregistrées":"structures",
        "Responsables":"responsables","Activités planifiées":"activites","Actualités publiées":"actualites",
        "Documents institutionnels":"documents"}
    members=_admin_scope_member_query()
    stats=[item for item in stats if _module_access(stat_sections.get(item["label"],""))]
    modules=[item for item in modules if _module_access(item[3])]
    can_view_members=_module_access("membres")
    can_view_structures=_module_access("structures")
    can_view_activities=_module_access("activites")
    can_view_news=_module_access("actualites")
    if not _module_access("finances"): finance_summary={}
    if not can_view_members: month_labels=[]; month_counts=[]
    if not can_view_activities: upcoming_events=[]
    if not can_view_news: recent_news=[]
    if session.get("admin_role","super_admin")=="super_admin":
        modules.append(("clipboard-list","Journal d’audit","Traçabilité des accès et opérations","audit"))
    membership_status_counts=[]
    if can_view_members:
        membership_status_counts=[
            members.filter_by(status="approved").count(),
            members.filter_by(status="pending").count(),
            members.filter_by(status="rejected").count()]
    finance_chart={"labels":["CDF","USD"],"income":[],"expense":[]}
    if _module_access("finances"):
        for currency in ("CDF","USD"):
            finance_chart["income"].append(finance_summary[currency]["income"])
            finance_chart["expense"].append(finance_summary[currency]["expense"])
    dashboard_kpis=[]
    preferred_labels=("Candidatures reçues","Adhésions validées","Dossiers en attente","Demandes rejetées","Cotisations à vérifier","Structures enregistrées")
    for label in preferred_labels:
        item=next((row for row in stats if row["label"]==label),None)
        if item: dashboard_kpis.append(item)
    return render_template("dashboard.html",now_label=datetime.now(timezone.utc).astimezone(timezone(timedelta(hours=1))).strftime("%d/%m/%Y"),stats=stats,modules=modules,month_labels=month_labels,
        month_counts=month_counts,upcoming_events=upcoming_events,recent_news=recent_news,
        finance_summary=finance_summary,can_view_members=can_view_members,
        can_view_structures=can_view_structures,can_view_activities=can_view_activities,
        can_view_news=can_view_news,membership_status_counts=membership_status_counts,
        finance_chart=finance_chart,dashboard_kpis=dashboard_kpis)

def _audit(action,entity,entity_id=None,detail=""):
    db.session.add(AuditLog(actor=session.get("admin_username","admin"),action=action,entity=entity,entity_id=str(entity_id or ""),detail=(detail or "")[:500]))


def _malipo_enabled():
    key=os.environ.get("MALIPO_API_KEY","").strip()
    return bool(key.startswith(("sk_test_","sk_live_")) and os.environ.get("MALIPO_WEBHOOK_SECRET","").strip())


def _malipo_is_sandbox():
    return os.environ.get("MALIPO_API_KEY","").strip().startswith("sk_test_")


def _malipo_amount_minor(amount,currency):
    currency=(currency or "").upper()
    if currency=="CDF": return int(amount*Decimal("100"))
    if currency=="USD":
        if amount!=amount.to_integral_value(): raise ValueError("Malipo exige un montant entier en USD.")
        return int(amount)
    raise ValueError("Devise Malipo non prise en charge.")


def _malipo_api_request(method,path,payload=None,idempotency_key=None):
    import json
    from urllib.request import Request,urlopen
    from urllib.error import HTTPError,URLError
    key=os.environ.get("MALIPO_API_KEY","").strip()
    if not key: raise RuntimeError("La clé API Malipo n’est pas configurée.")
    base=os.environ.get("MALIPO_API_BASE_URL","https://api.malipo.dev/v1").strip().rstrip("/")
    body=json.dumps(payload,ensure_ascii=False).encode("utf-8") if payload is not None else None
    headers={"Authorization":"Bearer "+key,"Accept":"application/json","Content-Type":"application/json"}
    if idempotency_key: headers["Idempotency-Key"]=idempotency_key
    req=Request(base+path,data=body,headers=headers,method=method.upper())
    try:
        with urlopen(req,timeout=20) as response:
            result=json.loads(response.read(1024*1024).decode("utf-8") or "{}")
            if not isinstance(result,dict): raise RuntimeError("Réponse du prestataire invalide.")
            return result
    except HTTPError as exc:
        app.logger.warning("Malipo HTTP %s",exc.code)
        raise RuntimeError("Le prestataire a refusé la demande (HTTP %s)."%exc.code)
    except (URLError,TimeoutError,ValueError) as exc:
        app.logger.warning("Malipo indisponible: %s",type(exc).__name__)
        raise RuntimeError("Le service de paiement est momentanément indisponible.")


def _malipo_webhook_valid(raw_body,timestamp,signature):
    import hashlib,hmac,time
    from datetime import datetime
    secret=os.environ.get("MALIPO_WEBHOOK_SECRET","").strip()
    if not secret or not timestamp or not signature: return False
    try: stamp=datetime.fromisoformat(timestamp.replace("Z","+00:00")).timestamp()
    except (TypeError,ValueError): return False
    if abs(time.time()-stamp)>300: return False
    expected=hmac.new(secret.encode("utf-8"),timestamp.encode("utf-8")+b"."+raw_body,hashlib.sha256).hexdigest()
    supplied=signature.strip().lower()
    if supplied.startswith("sha256="): supplied=supplied[7:]
    return hmac.compare_digest(expected,supplied)


def _malipo_apply_charge(gateway,charge,event_id=None):
    mode = "malipo_sandbox" if _malipo_is_sandbox() else "malipo_live"
    if gateway.provider != mode:
        raise ValueError("Mode de paiement différent ou historique non classifié : contrôle financier requis.")
    if not isinstance(charge,dict) or str(charge.get("id") or "")!=str(gateway.provider_charge_id or ""):
        raise ValueError("Identifiant de transaction Malipo incohérent.")
    received_amount=charge.get("amount")
    if type(received_amount) is not int:
        raise ValueError("Montant confirmé par Malipo invalide.")
    if received_amount!=gateway.amount_minor: raise ValueError("Le montant confirmé ne correspond pas à la demande.")
    if str(charge.get("currency") or "").upper()!=gateway.currency:
        raise ValueError("La devise confirmée ne correspond pas à la demande.")
    provider_status=str(charge.get("status") or "pending").lower()
    succeeded=provider_status in {"succeeded","paid","completed"}
    failed=provider_status in {"failed","declined","expired","cancelled","canceled"}
    contribution=ContributionRequest.query.filter_by(id=gateway.contribution_id).with_for_update().first()
    if not contribution: raise ValueError("Demande de cotisation introuvable.")
    if mode == "malipo_sandbox":
        if contribution.status not in {"test_pending","test_succeeded","test_failed"}:
            raise ValueError("Demande de test non isolée : contrôle financier requis.")
        if contribution.status == "test_succeeded":
            return "test_succeeded"
        gateway.status=provider_status
        gateway.webhook_event_id=event_id or gateway.webhook_event_id
        gateway.updated_at=datetime.now(timezone.utc)
        contribution.status="test_succeeded" if succeeded else ("test_failed" if failed else "test_pending")
        db.session.commit()
        return contribution.status
    if contribution.status == "confirmed":
        return "confirmed"
    if contribution.status != "pending":
        raise ValueError("Demande non éligible à une confirmation automatique.")
    gateway.status=provider_status
    gateway.webhook_event_id=event_id or gateway.webhook_event_id
    gateway.last_error=("Statut prestataire : "+provider_status) if failed else None
    gateway.updated_at=datetime.now(timezone.utc)
    receipt_member=None
    if succeeded and contribution.status=="pending":
        contribution.status="confirmed"
        contribution.provider_transaction=gateway.provider_charge_id
        finance_ref="COTISATION-"+contribution.reference
        if not FinanceEntry.query.filter_by(reference=finance_ref).first():
            db.session.add(FinanceEntry(entry_type="income",category="Cotisation membre",
                description="Cotisation confirmée automatiquement par Malipo",
                amount=contribution.amount,currency=contribution.currency,reference=finance_ref))
        member_for_dues=MembershipApplication.query.filter_by(reference=contribution.member_reference,status="approved").first()
        if member_for_dues:
            period=contribution.created_at.strftime("%Y-%m")
            setting=ApplicationSetting.query.filter_by(key="dues_period_"+str(member_for_dues.id)+"_"+period).first()
            if setting and setting.value=="pending:"+contribution.reference:
                setting.value="paid:"+contribution.reference
        _audit("confirmation automatique Malipo","cotisation",contribution.id,
               f"{contribution.reference} · transaction {gateway.provider_charge_id}")
        _notify_member(contribution.member_reference,"Cotisation confirmée",
            f"Votre cotisation {contribution.reference} a été confirmée par le prestataire.",
            "cotisation","/espace-membre#cotisations")
        receipt_member=MembershipApplication.query.filter_by(reference=contribution.member_reference,status="approved").first()
    db.session.commit()
    if receipt_member:
        try: _send_contribution_receipt(contribution,receipt_member)
        except Exception: app.logger.exception("Envoi du reçu PUNA après paiement Malipo impossible")
    return "confirmed" if succeeded else ("failed" if failed else "pending")


@app.route("/cotisation/paiement/<reference>",methods=["POST"])
def malipo_start(reference):
    if not _malipo_enabled():
        flash("Le paiement en ligne n’est pas encore activé. Contactez le service financier pour les modalités officielles.","warning")
        return redirect(url_for("cotisation"))
    contribution=ContributionRequest.query.filter_by(reference=reference).with_for_update().first_or_404()
    sandbox=_malipo_is_sandbox()
    if sandbox and not (session.get("admin_authenticated") and _module_access("finances")): abort(403)
    if contribution.status!=("test_pending" if sandbox else "pending"): abort(409)
    member=MembershipApplication.query.filter_by(reference=contribution.member_reference,status="approved").first()
    if not member: abort(403)
    networks={"mpesa":"VODACOM_MPESA","airtel_money":"AIRTEL_MONEY","orange_money":"ORANGE_MONEY"}
    if contribution.method not in networks and contribution.method!="card":
        flash("Ce moyen de paiement est traité manuellement par le service financier.","info")
        return redirect(url_for("cotisation"))
    brand=request.form.get("card_brand","").strip().lower() if contribution.method=="card" else ""
    if contribution.method=="card" and (contribution.currency!="USD" or brand not in {"visa","mastercard"} or contribution.amount!=contribution.amount.to_integral_value()):
        flash("Pour Visa ou Mastercard, sélectionnez le réseau et un montant entier en USD.","error")
        return redirect(url_for("cotisation"))
    if contribution.currency=="CDF" and not _malipo_is_sandbox():
        flash("Malipo n’accepte actuellement que l’USD en environnement réel. Votre demande en CDF reste à traiter manuellement par le service financier ; aucun débit n’a été lancé.","warning")
        return redirect(url_for("cotisation"))
    if contribution.currency=="USD" and contribution.amount!=contribution.amount.to_integral_value():
        flash("Malipo attend un montant entier en USD pour ce moyen de paiement. Corrigez le montant ou choisissez le traitement manuel.","warning")
        return redirect(url_for("cotisation"))
    if contribution.method!="card":
        phone=contribution.payer_phone
        digits="".join(ch for ch in phone if ch.isdigit())
        if not phone.startswith("+243") or len(digits) not in (12,13):
            flash("Le numéro Mobile Money doit être au format congolais +243…","error")
            return redirect(url_for("cotisation"))
    import uuid
    gateway=GatewayTransaction.query.filter_by(contribution_id=contribution.id).first()
    mode="malipo_sandbox" if sandbox else "malipo_live"
    if gateway and gateway.provider!=mode: abort(409)
    if gateway and gateway.provider_charge_id:
        return redirect(url_for("malipo_status",token=gateway.public_token))
    if gateway:
        created=gateway.created_at
        if created.tzinfo is None: created=created.replace(tzinfo=timezone.utc)
        if (datetime.now(timezone.utc)-created).total_seconds()>=23*3600:
            flash("Cette tentative nécessite un rapprochement financier avant toute relance.","warning")
            return redirect(url_for("malipo_status",token=gateway.public_token))
    amount_minor=_malipo_amount_minor(contribution.amount,contribution.currency)
    if gateway is None:
        gateway=GatewayTransaction(contribution_id=contribution.id,provider=mode,public_token=secrets.token_urlsafe(32),
            idempotency_key=str(uuid.uuid4()),network="CARD" if contribution.method=="card" else networks[contribution.method],
            amount_minor=amount_minor,currency=contribution.currency,status="initializing")
        db.session.add(gateway)
    else:
        # Reuse the original key for the same charge, including after a lost response.
        gateway.status="initializing"; gateway.last_error=None
    db.session.commit()
    try:
        callback=os.environ.get("MALIPO_WEBHOOK_URL","").strip() or url_for("malipo_webhook",_external=True,_scheme="https")
        payload={"amount":gateway.amount_minor,"currency":gateway.currency,
            "description":"PUNA - Cotisation - "+contribution.reference,
            "metadata":{"puna_contribution_reference":contribution.reference,
                        "puna_member_reference":member.reference},
            "callback_url":callback}
        if contribution.method=="card": payload["payment_method"]="card"
        else: payload.update({"phone":contribution.payer_phone,"network":gateway.network})
        response=_malipo_api_request("POST","/charges",payload,gateway.idempotency_key)
        charge_id=str(response.get("id") or "")
        if not charge_id: raise RuntimeError("Malipo n’a pas retourné de référence de transaction.")
        gateway.provider_charge_id=charge_id
        gateway.status=str(response.get("status") or "pending").lower()
        gateway.updated_at=datetime.now(timezone.utc)
        db.session.commit()
        if contribution.method=="card":
            from urllib.parse import urlparse
            action=response.get("next_action") or {}
            payment_url=str(action.get("payment_url") or "")
            params=action.get("params") or {}
            parsed=urlparse(payment_url); host=(parsed.hostname or "").lower()
            if action.get("type")!="cybersource_redirect" or parsed.scheme!="https" or not (host=="cybersource.com" or host.endswith(".cybersource.com")) or not isinstance(params,dict) or not params:
                gateway.last_error="Session CyberSource sécurisée invalide."
                db.session.commit()
                raise RuntimeError("Le prestataire n’a pas retourné une session CyberSource sécurisée valide.")
            return render_template("puna_card_redirect.html",payment_url=payment_url,params=params,
                status_url=url_for("malipo_status",token=gateway.public_token),
                reference=contribution.reference,card_brand=brand.upper())
        return redirect(url_for("malipo_status",token=gateway.public_token))
    except Exception as exc:
        app.logger.warning("Initialisation Malipo refusée : %s",type(exc).__name__)
        db.session.rollback()
        gateway=GatewayTransaction.query.filter_by(contribution_id=contribution.id).first_or_404()
        if not gateway.provider_charge_id:
            gateway.last_error="Réponse prestataire non confirmée : vérifier avant toute nouvelle opération."
            gateway.status="initializing"
            gateway.updated_at=datetime.now(timezone.utc)
            db.session.commit()
        flash("La réponse du prestataire n’a pas pu être confirmée. Ne répétez pas le paiement sans vérifier son statut.","warning")
        return redirect(url_for("malipo_status",token=gateway.public_token))


@app.route("/cotisation/paiement/statut/<token>",methods=["GET"])
def malipo_status(token):
    gateway=GatewayTransaction.query.filter_by(public_token=token).first_or_404()
    contribution=db.session.get(ContributionRequest,gateway.contribution_id)
    if request.args.get("refresh")=="1" and _malipo_enabled() and gateway.provider_charge_id and gateway.provider==("malipo_sandbox" if _malipo_is_sandbox() else "malipo_live"):
        try:
            api_path="/transactions/" if gateway.network=="CARD" else "/charges/"
            charge=_malipo_api_request("GET",api_path+gateway.provider_charge_id)
            _malipo_apply_charge(gateway,charge)
        except Exception:
            db.session.rollback()
            app.logger.exception("Actualisation du statut Malipo impossible")
    db.session.refresh(gateway); db.session.refresh(contribution)
    return render_template("puna_payment_status.html",gateway=gateway,contribution=contribution,
        refresh_url=url_for("malipo_status",token=token,refresh=1),sandbox=gateway.provider=="malipo_sandbox")


@app.route("/webhooks/malipo",methods=["POST"])
@csrf.exempt
def malipo_webhook():
    import json
    raw=request.get_data(cache=False,as_text=False)
    if not _malipo_webhook_valid(raw,request.headers.get("X-Webhook-Timestamp",""),request.headers.get("X-Webhook-Signature","")):
        return {"ok":False,"error":"invalid_signature"},400
    try: event=json.loads(raw.decode("utf-8"))
    except (ValueError,UnicodeDecodeError): return {"ok":False,"error":"invalid_json"},400
    if not isinstance(event, dict):
        return {"ok":False,"error":"invalid_event"},400
    event_id=event.get("id")
    event_type=event.get("type")
    if not isinstance(event_id,str) or not event_id or len(event_id)>160 or not isinstance(event_type,str) or not event_type:
        return {"ok":False,"error":"invalid_event"},400
    if event_type not in {"charge.succeeded","charge.failed","charge.declined","charge.expired"}:
        return {"ok":True,"ignored":True},200
    data=event.get("data")
    if not isinstance(data,dict):
        return {"ok":False,"error":"invalid_event"},400
    obj=data.get("object")
    # Standard envelope contains a nested charge; some deliveries contain
    # a flat charge with object="charge". Never trust amounts from the webhook.
    if isinstance(obj,dict):
        charge_id=obj.get("id")
    elif obj=="charge" or obj is None:
        charge_id=data.get("id")
    else:
        return {"ok":False,"error":"invalid_event"},400
    if not isinstance(charge_id,str) or not charge_id or len(charge_id)>120:
        return {"ok":False,"error":"invalid_event"},400
    if GatewayTransaction.query.filter_by(webhook_event_id=event_id).first():
        return {"ok":True,"duplicate":True},200
    gateway=GatewayTransaction.query.filter_by(provider_charge_id=charge_id).first()
    if not gateway:
        order=StoreOrder.query.filter_by(charge_id=charge_id).first()
        if not order: return {"ok":True,"ignored":True},200
        try:
            _store_apply_charge(order,_malipo_api_request("GET","/charges/"+charge_id))
        except Exception:
            db.session.rollback()
            app.logger.exception("Webhook commande Malipo non appliqué")
            return {"ok":False,"error":"verification_failed"},503
        return {"ok":True},200
    try:
        api_path="/transactions/" if gateway.network=="CARD" else "/charges/"
        charge=_malipo_api_request("GET",api_path+charge_id)
        _malipo_apply_charge(gateway,charge,event_id=event_id)
    except Exception:
        db.session.rollback()
        app.logger.exception("Webhook Malipo reçu mais non appliqué")
        return {"ok":False,"error":"verification_failed"},503
    return {"ok":True},200


def _module_access(section):
    if _admin_is_superuser():
        return True
    modules={"structures":"structures","membres":"members","responsables":"officials",
        "activites":"activities","actualites":"news","documents":"documents","medias":"media","inventaire":"inventory",
        "finances":"finances","administration":"administration"}
    module=modules.get(section)
    if not module:
        return False
    scope=_admin_scope_record()
    if scope and scope.scope_type!="national" and module in {"activities","news","documents","media","finances","administration"}:
        # Ces registres ne portent pas encore de rattachement territorial fiable : refus plutôt que fuite interprovinciale.
        return False
    action="read" if request.method=="GET" else _permission_action_for_request(request.endpoint or "")
    return _admin_has_permission(f"{module}.{action}") or _admin_has_permission(f"{module}.manage")

def _media_thumbnail_bytes(upload):
    if not upload or not upload.filename:
        return None
    raw=upload.read(8*1024*1024+1)
    if not raw or len(raw)>8*1024*1024 or upload.mimetype not in {"image/jpeg","image/png","image/webp"}:
        raise ValueError("La miniature doit être une image JPG, PNG ou WEBP de 8 Mo maximum.")
    image=Image.open(BytesIO(raw))
    if image.format not in {"JPEG","PNG","WEBP"} or image.width*image.height>24_000_000:
        raise ValueError("La miniature est invalide ou trop grande.")
    image=ImageOps.exif_transpose(image).convert("RGB")
    image.thumbnail((960,640),Image.Resampling.LANCZOS)
    output=BytesIO()
    image.save(output,format="JPEG",quality=84,optimize=True)
    return output.getvalue()


def _public_media_query():
    return PartyMedia.query.filter_by(is_public=True,is_archived=False).order_by(PartyMedia.uploaded_at.desc())


@app.route("/gestion/medias",methods=["GET","POST"])
@admin_required
def manage_media():
    if not _module_access("medias"):
        abort(403)
    if request.method=="POST":
        title=request.form.get("title","").strip()[:180]
        description=request.form.get("description","").strip()[:800]
        album=request.form.get("album","").strip()[:120] or "Galerie officielle"
        uploads=[f for f in request.files.getlist("files") if f and f.filename]
        if not uploads:
            legacy=request.files.get("file")
            if legacy and legacy.filename:
                uploads=[legacy]
        if not uploads:
            flash("Sélectionnez au moins une photo ou une vidéo.","error")
            return redirect(url_for("manage_media"))
        if len(uploads)>30:
            flash("Vous pouvez importer au maximum 30 fichiers à la fois.","error")
            return redirect(url_for("manage_media"))
        created=0
        try:
            for upload in uploads:
                filename=os.path.basename(upload.filename.replace("\\","/"))[:255]
                extension=os.path.splitext(filename)[1].lower()
                mimetype=(upload.mimetype or "").lower()
                if mimetype not in {"image/jpeg","image/png","image/webp","video/mp4","video/webm"}:
                    mimetype={".jpg":"image/jpeg",".jpeg":"image/jpeg",".png":"image/png",".webp":"image/webp",".mp4":"video/mp4",".webm":"video/webm"}.get(extension,mimetype)
                item_title=(title if len(uploads)==1 and title else os.path.splitext(filename)[0])[:180]
                if not item_title:
                    item_title="Photo de la galerie"
                if mimetype in {"image/jpeg","image/png","image/webp"}:
                    raw=upload.read(10*1024*1024+1)
                    if not raw or len(raw)>10*1024*1024:
                        raise ValueError(f"{filename} : une photo ne peut pas dépasser 10 Mo.")
                    image=Image.open(BytesIO(raw))
                    if image.format not in {"JPEG","PNG","WEBP"} or image.width*image.height>30_000_000:
                        raise ValueError(f"{filename} : photo invalide ou dimensions trop importantes.")
                    image=ImageOps.exif_transpose(image).convert("RGB")
                    image.thumbnail((2400,2400),Image.Resampling.LANCZOS)
                    optimized=BytesIO()
                    image.save(optimized,format="JPEG",quality=88,optimize=True)
                    file_data=optimized.getvalue()
                    thumbnail=_media_thumbnail_bytes_from_image(image)
                    mimetype="image/jpeg"
                    media_type="image"
                elif mimetype in {"video/mp4","video/webm"}:
                    if len(uploads)>1:
                        raise ValueError("Pour un envoi multiple, sélectionnez uniquement des photos. Les vidéos s’ajoutent une par une.")
                    file_data=upload.read(50*1024*1024+1)
                    if not file_data or len(file_data)>50*1024*1024:
                        raise ValueError("Une vidéo ne peut pas dépasser 50 Mo.")
                    if mimetype=="video/mp4" and b"ftyp" not in file_data[:32]:
                        raise ValueError("Le fichier ne semble pas être une vidéo MP4 valide.")
                    if mimetype=="video/webm" and not file_data.startswith(b"\x1aE\xdf\xa3"):
                        raise ValueError("Le fichier ne semble pas être une vidéo WEBM valide.")
                    thumbnail=_media_thumbnail_bytes(request.files.get("thumbnail"))
                    media_type="video"
                else:
                    raise ValueError(f"{filename} : format non accepté. Utilisez JPG, PNG, WEBP, MP4 ou WEBM.")
                item=PartyMedia(title=item_title,description=description,album=album,media_type=media_type,
                    filename=filename,mimetype=mimetype,file_data=file_data,thumbnail_data=thumbnail,
                    thumbnail_mimetype="image/jpeg" if thumbnail else None,is_public=False,is_archived=False,
                    uploaded_by=session.get("admin_username","administrateur"))
                db.session.add(item)
                db.session.flush()
                _audit("ajout média","galerie",item.id,f"{media_type} · {item_title}")
                created+=1
            db.session.commit()
        except (ValueError,OSError) as exc:
            db.session.rollback()
            flash(str(exc) or "Un des fichiers médias est invalide. Aucun fichier n’a été ajouté.","error")
            return redirect(url_for("manage_media"))
        flash(f"{created} média(s) ajouté(s) à la galerie en brouillon. Publiez-les après vérification.","success")
        return redirect(url_for("manage_media"))
    items=PartyMedia.query.order_by(PartyMedia.is_archived.asc(),PartyMedia.uploaded_at.desc()).all()
    return render_template("module.html",module="media",title="Galerie photos & vidéos",
        description="Ajoutez plusieurs photos en une seule opération, organisez-les par album et publiez uniquement les médias vérifiés.",
        media_items=items)


@app.route("/gestion/medias/<int:media_id>/modifier",methods=["POST"])
@admin_required
def update_media(media_id):
    if not _admin_has_permission("media.update"):
        abort(403)
    item=db.session.get(PartyMedia,media_id) or abort(404)
    title=request.form.get("title","").strip()[:180]
    if not title:
        flash("Le titre du média est obligatoire.","error")
        return redirect(url_for("manage_media"))
    if item.is_archived:
        abort(400)
    replacement = request.files.get("replacement")
    if replacement and replacement.filename:
        if item.media_type != "image":
            abort(400)
        try:
            raw = replacement.read(10 * 1024 * 1024 + 1)
            if not raw or len(raw) > 10 * 1024 * 1024:
                raise ValueError("Photo de 10 Mo maximum.")
            with Image.open(BytesIO(raw)) as source:
                if source.format not in {"JPEG", "PNG", "WEBP"} or source.width * source.height > 30_000_000:
                    raise ValueError("Photo invalide.")
                image = ImageOps.exif_transpose(source).convert("RGB")
                image.thumbnail((2400, 2400), Image.Resampling.LANCZOS)
                optimized = BytesIO()
                image.save(optimized, format="JPEG", quality=88, optimize=True)
                item.file_data = optimized.getvalue()
                item.thumbnail_data = _media_thumbnail_bytes_from_image(image)
                item.filename = os.path.splitext(os.path.basename(replacement.filename))[0][:240] + ".jpg"
                item.mimetype = item.thumbnail_mimetype = "image/jpeg"
        except (ValueError, OSError, Image.DecompressionBombError):
            db.session.rollback()
            flash("Photo invalide : JPG, PNG ou WEBP, 10 Mo maximum.", "error")
            return redirect(url_for("manage_media"))
    item.title=title
    item.description=request.form.get("description","").strip()[:800]
    item.album=request.form.get("album","").strip()[:120] or "Galerie officielle"
    _audit("modification média","galerie",item.id,item.title)
    db.session.commit()
    flash("Informations du média mises à jour.","success")
    return redirect(url_for("manage_media"))


@app.route("/gestion/medias/<int:media_id>/publication",methods=["POST"])
@admin_required
def toggle_media_publication(media_id):
    if not _admin_has_permission("media.publish"):
        abort(403)
    item=db.session.get(PartyMedia,media_id) or abort(404)
    if item.is_archived:
        abort(400)
    item.is_public=not item.is_public
    item.published_at=datetime.now(timezone.utc) if item.is_public else None
    _audit("publication média" if item.is_public else "dépublication média","galerie",item.id,item.title)
    db.session.commit()
    flash("Média publié sur le site public." if item.is_public else "Média retiré de la galerie publique.","success")
    return redirect(url_for("manage_media"))


@app.route("/gestion/medias/<int:media_id>/archiver",methods=["POST"])
@admin_required
def archive_media(media_id):
    if not _admin_has_permission("media.archive"):
        abort(403)
    item=db.session.get(PartyMedia,media_id) or abort(404)
    item.is_archived=True
    item.is_public=False
    _audit("archivage média","galerie",item.id,item.title)
    db.session.commit()
    flash("Média archivé. Le fichier est conservé dans la base et n’est plus public.","success")
    return redirect(url_for("manage_media"))


@app.route("/gestion/medias/<int:media_id>/restaurer", methods=["POST"])
@admin_required
def restore_media(media_id):
    if not _admin_has_permission("media.archive"):
        abort(403)
    item = db.session.get(PartyMedia, media_id) or abort(404)
    if not item.is_archived:
        abort(400)
    item.is_archived = False
    item.is_public = False
    item.published_at = None
    _audit("restauration média", "galerie", item.id, item.title)
    db.session.commit()
    flash("Média restauré en brouillon.", "success")
    return redirect(url_for("manage_media"))


@app.route("/gestion/medias/<int:media_id>/supprimer", methods=["POST"])
@admin_required
def delete_media(media_id):
    if not _admin_has_permission("media.delete"):
        abort(403)
    item = db.session.get(PartyMedia, media_id) or abort(404)
    if request.form.get("confirm_delete") != "yes":
        abort(400)
    _audit("suppression définitive média", "galerie", item.id, item.title)
    db.session.delete(item)
    db.session.commit()
    flash("Média supprimé définitivement de la base.", "success")
    return redirect(url_for("manage_media"))


@app.route("/medias/<int:media_id>/fichier")
def public_media_file(media_id):
    item=db.session.get(PartyMedia,media_id) or abort(404)
    if not item.is_public or item.is_archived:
        abort(404)
    return send_file(BytesIO(item.file_data),mimetype=item.mimetype,download_name=item.filename,
        as_attachment=False,conditional=True,max_age=0)


@app.route("/medias/<int:media_id>/miniature")
def public_media_thumbnail(media_id):
    item=db.session.get(PartyMedia,media_id) or abort(404)
    if not item.is_public or item.is_archived or not item.thumbnail_data:
        abort(404)
    return send_file(BytesIO(item.thumbnail_data),mimetype=item.thumbnail_mimetype or "image/jpeg",
        as_attachment=False,max_age=0)


@app.route("/gestion/medias/<int:media_id>/fichier")
@admin_required
def admin_media_file(media_id):
    if not _module_access("medias"):
        abort(403)
    item=db.session.get(PartyMedia,media_id) or abort(404)
    return send_file(BytesIO(item.file_data),mimetype=item.mimetype,download_name=item.filename,
        as_attachment=False,conditional=True,max_age=0)


@app.route("/gestion/medias/<int:media_id>/miniature")
@admin_required
def admin_media_thumbnail(media_id):
    if not _module_access("medias"):
        abort(403)
    item=db.session.get(PartyMedia,media_id) or abort(404)
    if not item.thumbnail_data:
        abort(404)
    return send_file(BytesIO(item.thumbnail_data),mimetype=item.thumbnail_mimetype or "image/jpeg",
        as_attachment=False,max_age=0)


def _media_thumbnail_bytes_from_image(image):
    thumbnail=image.copy()
    thumbnail.thumbnail((960,640),Image.Resampling.LANCZOS)
    output=BytesIO()
    thumbnail.save(output,format="JPEG",quality=84,optimize=True)
    return output.getvalue()


INVENTORY_CATEGORIES=["Mobilier","Matériel informatique","Matériel de bureau","Équipement audiovisuel","Équipement électrique","Véhicule","Autre"]
INVENTORY_CONDITIONS={"neuf":"Neuf","bon":"Bon état","a_reparer":"À réparer","hors_service":"Hors service"}
INVENTORY_MOVEMENT_TYPES={"affectation":"Affectation","transfert":"Transfert","reparation":"Réparation","retour":"Retour","inventaire":"Contrôle d’inventaire","sortie":"Sortie du service"}


@app.route("/gestion/inventaire",methods=["GET","POST"])
@admin_required
def manage_inventory():
    if not _module_access("inventaire"):
        abort(403)
    if request.method=="POST":
        name=request.form.get("name","").strip()[:180]
        category=request.form.get("category","").strip()
        quantity=request.form.get("quantity",1,type=int)
        location=request.form.get("location","").strip()[:180]
        province=request.form.get("province","").strip()[:100]
        condition=request.form.get("condition","bon").strip()
        unit_id=request.form.get("unit_id",type=int) or None
        unit=db.session.get(OrganizationalUnit,unit_id) if unit_id else None
        scope=_admin_scope_record()
        if scope and scope.scope_type=="province" and (province or "").strip().casefold()!=(scope.province or "").strip().casefold():
            abort(404)
        if scope and scope.scope_type=="unit":
            root=db.session.get(OrganizationalUnit,scope.unit_id) if scope.unit_id else None
            if not unit or not _admin_scope_allows_unit(unit.id) or not root or (province or "").strip().casefold()!=(root.province or "").strip().casefold():
                abort(404)
        if unit and (unit.province or "").strip().casefold()!=(province or "").strip().casefold():
            abort(400)
        if not name or category not in INVENTORY_CATEGORIES or quantity<1 or not location or condition not in INVENTORY_CONDITIONS or (unit_id and not unit):
            flash("Vérifiez le nom, la catégorie, la quantité, l’état et la localisation du bien.","error")
            return redirect(url_for("manage_inventory"))
        code=request.form.get("asset_code","").strip().upper()[:40]
        if not code:
            code="PUNA-INV-"+secrets.token_hex(4).upper()
        if InventoryItem.query.filter_by(asset_code=code).first():
            flash("Ce numéro d’inventaire existe déjà.","error")
            return redirect(url_for("manage_inventory"))
        item=InventoryItem(asset_code=code,name=name,category=category,quantity=quantity,condition=condition,
            location=location,province=province,unit_id=unit.id if unit else None,
            custodian=request.form.get("custodian","").strip()[:140],
            acquired_on=request.form.get("acquired_on","").strip()[:20],
            notes=request.form.get("notes","").strip()[:800],
            created_by=session.get("admin_username","administrateur"))
        db.session.add(item); db.session.flush()
        db.session.add(InventoryMovement(item_id=item.id,movement_type="inventaire",quantity=quantity,
            to_location=location,responsible=item.custodian,note="Enregistrement initial du bien.",
            created_by=session.get("admin_username","administrateur")))
        _audit("création bien inventorié","inventaire",item.id,f"{code} · {name}")
        db.session.commit()
        flash("Bien enregistré dans l’inventaire. Aucune écriture financière n’a été créée.","success")
        return redirect(url_for("manage_inventory"))
    items=InventoryItem.query.filter_by(is_archived=False).order_by(InventoryItem.category,InventoryItem.name).all()
    scope=_admin_scope_record()
    if scope and scope.scope_type!="national":
        if scope.scope_type=="province": items=[x for x in items if (x.province or "").strip().casefold()==(scope.province or "").strip().casefold()]
        else:
            allowed_ids=_admin_scope_unit_ids(scope); items=[x for x in items if x.unit_id in allowed_ids]
    movements=InventoryMovement.query.order_by(InventoryMovement.created_at.desc()).limit(500).all()
    visible_item_ids={x.id for x in items}
    movements=[m for m in movements if m.item_id in visible_item_ids][:100]
    inventory_item_labels={row.id:f"{row.asset_code} · {row.name}" for row in InventoryItem.query.all()}
    units=OrganizationalUnit.query.filter_by(active=True).order_by(OrganizationalUnit.name).all()
    scope=_admin_scope_record()
    if scope and scope.scope_type!="national":
        if scope.scope_type=="province": units=[u for u in units if (u.province or "").strip().casefold()==(scope.province or "").strip().casefold()]
        else:
            allowed_ids=_admin_scope_unit_ids(scope); units=[u for u in units if u.id in allowed_ids]
    return render_template("module.html",module="inventory",title="Intendance & inventaire",
        description="Suivi du mobilier, des équipements, des affectations et des mouvements de patrimoine. Ce module ne gère pas l’argent.",
        inventory_items=items,inventory_movements=movements,inventory_units=units,inventory_item_labels=inventory_item_labels,
        inventory_categories=INVENTORY_CATEGORIES,inventory_conditions=INVENTORY_CONDITIONS,
        inventory_movement_types=INVENTORY_MOVEMENT_TYPES)


@app.route("/gestion/inventaire/<int:item_id>/modifier",methods=["POST"])
@admin_required
def update_inventory_item(item_id):
    if not _admin_has_permission("inventory.update"):
        abort(403)
    item=db.session.get(InventoryItem,item_id) or abort(404)
    if item.is_archived or not _admin_scope_allows_unit(item.unit_id) or not _admin_scope_allows_province(item.province): abort(404)
    name=request.form.get("name","").strip()[:180]
    category=request.form.get("category","").strip()
    quantity=request.form.get("quantity",1,type=int)
    condition=request.form.get("condition","bon").strip()
    location=request.form.get("location","").strip()[:180]
    if not name or category not in INVENTORY_CATEGORIES or quantity<1 or condition not in INVENTORY_CONDITIONS or not location:
        flash("Vérifiez les informations du bien.","error")
        return redirect(url_for("manage_inventory"))
    old_location=item.location
    old_quantity=item.quantity
    item.name=name; item.category=category; item.quantity=quantity; item.condition=condition
    new_province=request.form.get("province","").strip()[:100]
    if not _admin_scope_allows_province(new_province): abort(404)
    if item.unit_id:
        linked_unit=db.session.get(OrganizationalUnit,item.unit_id)
        if not linked_unit or (linked_unit.province or "").strip().casefold()!=(new_province or "").strip().casefold(): abort(400)
    item.location=location; item.province=new_province
    item.custodian=request.form.get("custodian","").strip()[:140]
    item.notes=request.form.get("notes","").strip()[:800]
    item.updated_at=datetime.now(timezone.utc)
    if old_location!=location:
        db.session.add(InventoryMovement(item_id=item.id,movement_type="transfert",quantity=quantity,
            from_location=old_location,to_location=location,responsible=item.custodian,
            note="Changement de localisation depuis la fiche du bien.",
            created_by=session.get("admin_username","administrateur")))
    if old_quantity!=quantity:
        db.session.add(InventoryMovement(item_id=item.id,movement_type="inventaire",quantity=quantity,
            from_location=old_location,to_location=location,responsible=item.custodian,
            note=f"Ajustement de quantité : {old_quantity} → {quantity}.",
            created_by=session.get("admin_username","administrateur")))
    _audit("modification bien inventorié","inventaire",item.id,item.asset_code)
    db.session.commit()
    flash("Fiche du bien mise à jour et mouvement consigné si la localisation a changé.","success")
    return redirect(url_for("manage_inventory"))


@app.route("/gestion/inventaire/<int:item_id>/mouvement",methods=["POST"])
@admin_required
def inventory_movement(item_id):
    if not _admin_has_permission("inventory.update"):
        abort(403)
    item=db.session.get(InventoryItem,item_id) or abort(404)
    if item.is_archived or not _admin_scope_allows_unit(item.unit_id) or not _admin_scope_allows_province(item.province): abort(404)
    movement_type=request.form.get("movement_type","").strip()
    to_location=request.form.get("to_location","").strip()[:180]
    responsible=request.form.get("responsible","").strip()[:140]
    quantity=request.form.get("quantity",item.quantity,type=int)
    note=request.form.get("note","").strip()[:500]
    if movement_type not in INVENTORY_MOVEMENT_TYPES or quantity<1 or not to_location:
        flash("Précisez le type de mouvement, la quantité et la destination.","error")
        return redirect(url_for("manage_inventory"))
    if movement_type=="sortie":
        if quantity>item.quantity:
            flash("La quantité sortie ne peut pas dépasser le stock inventorié.","error")
            return redirect(url_for("manage_inventory"))
    elif quantity!=item.quantity:
        flash("Pour ce mouvement, indiquez la quantité totale enregistrée pour ce bien.","error")
        return redirect(url_for("manage_inventory"))
    previous_location=item.location
    movement=InventoryMovement(item_id=item.id,movement_type=movement_type,quantity=quantity,
        from_location=previous_location,to_location=to_location,responsible=responsible or item.custodian,
        note=note,created_by=session.get("admin_username","administrateur"))
    item.location=to_location
    if responsible: item.custodian=responsible
    if movement_type=="sortie":
        item.quantity-=quantity
        if item.quantity==0: item.is_archived=True
    item.updated_at=datetime.now(timezone.utc)
    if movement_type=="reparation": item.condition="a_reparer"
    elif movement_type=="retour" and item.condition=="a_reparer": item.condition="bon"
    db.session.add(movement)
    _audit("mouvement inventaire","inventaire",item.id,f"{movement_type} · {previous_location} → {to_location}")
    db.session.commit()
    flash("Mouvement enregistré dans l’historique du patrimoine.","success")
    return redirect(url_for("manage_inventory"))


@app.route("/gestion/inventaire/<int:item_id>/archiver",methods=["POST"])
@admin_required
def archive_inventory_item(item_id):
    if not _admin_has_permission("inventory.archive"):
        abort(403)
    item=db.session.get(InventoryItem,item_id) or abort(404)
    if not _admin_scope_allows_unit(item.unit_id) or not _admin_scope_allows_province(item.province): abort(404)
    item.is_archived=True
    item.updated_at=datetime.now(timezone.utc)
    _audit("archivage bien inventorié","inventaire",item.id,item.asset_code)
    db.session.commit()
    flash("Bien archivé. Son historique est conservé.","success")
    return redirect(url_for("manage_inventory"))


@app.route("/structures",methods=["GET","POST"])
@admin_required
def structures_module():
    if not _module_access("structures"): abort(403)
    statutory_levels={"national","comite_executif_provincial","comite_urbain","comite_communal_territorial","comite_secteurs_cites","comite_groupements_quartiers_localites","cellule"}
    allowed_levels=statutory_levels|{"province","federation","section"}
    if request.method=="POST":
        if request.form.get("action")=="seed_provinces":
            scope=_admin_scope_record()
            if scope and scope.scope_type!="national":
                abort(403)
            try:
                with open(os.path.join(app.root_path,"static","data","rdc-administrative.json"),encoding="utf-8") as geo_file: province_names=[p["name"] for p in json.load(geo_file)["provinces"]]
                created=0
                for province_name in province_names:
                    exists=OrganizationalUnit.query.filter_by(level="comite_executif_provincial",province=province_name).first()
                    if not exists:
                        unit=OrganizationalUnit(name="Comité Exécutif Provincial — "+province_name,level="comite_executif_provincial",province=province_name,location=province_name,description="Organe provincial prévu par les Statuts du PUNA.")
                        db.session.add(unit); created+=1
                db.session.flush()
                _audit("initialisation","structures","26 provinces",str(created)+" comités exécutifs provinciaux créés")
                db.session.commit()
                flash(f"{created} Comité(s) Exécutif(s) Provincial(aux) créé(s). Les structures déjà présentes ont été conservées.","success")
            except Exception:
                db.session.rollback(); app.logger.exception("Initialisation des comités provinciaux impossible.")
                flash("Impossible d’initialiser les comités provinciaux. Aucune donnée existante n’a été supprimée.","error")
            return redirect(url_for("structures_module"))
        name=request.form.get("name","").strip(); level=request.form.get("level","").strip()
        province=request.form.get("province","").strip()[:100]
        parent_id=request.form.get("parent_id",type=int) or None
        parent=db.session.get(OrganizationalUnit,parent_id) if parent_id else None
        valid_parent=True
        if level=="comite_urbain": valid_parent=bool(parent and parent.level=="comite_executif_provincial" and parent.province==province)
        elif level=="comite_communal_territorial": valid_parent=bool(parent and parent.level in {"comite_urbain","comite_executif_provincial"} and parent.province==province)
        elif level in {"comite_secteurs_cites","comite_groupements_quartiers_localites","cellule"}: valid_parent=bool(parent and parent.province==province)
        scope=_admin_scope_record()
        if parent_id and (not parent or not _admin_scope_allows_unit(parent_id) or (parent.province or "").strip().casefold()!=(province or "").strip().casefold()):
            valid_parent=False
        if scope and scope.scope_type=="province" and (province or "").strip().casefold()!=(scope.province or "").strip().casefold():
            valid_parent=False
        if scope and scope.scope_type=="unit":
            if not parent_id or not _admin_scope_allows_unit(parent_id):
                valid_parent=False
            root=db.session.get(OrganizationalUnit,scope.unit_id) if scope.unit_id else None
            if not root or (province or "").strip().casefold()!=(root.province or "").strip().casefold():
                valid_parent=False
        if not name or level not in allowed_levels or not valid_parent:
            flash("Vérifiez le nom, le niveau et le rattachement hiérarchique de la structure.","error")
        else:
            duplicate=OrganizationalUnit.query.filter_by(level=level,province=province,name=name).first()
            if duplicate: flash("Cette structure existe déjà dans cette province.","error")
            else:
                unit=OrganizationalUnit(name=name,level=level,province=province,
                    location=request.form.get("location","").strip()[:180],parent_id=parent_id,
                    description=request.form.get("description","").strip()[:2000])
                db.session.add(unit); db.session.flush(); _audit("création","structure",unit.id,name); db.session.commit()
                flash("Structure enregistrée.","success")
        return redirect(url_for("structures_module"))
    units=OrganizationalUnit.query.order_by(OrganizationalUnit.level,OrganizationalUnit.name).all()
    scope=_admin_scope_record()
    if scope and scope.scope_type!="national":
        if scope.scope_type=="province": units=[u for u in units if (u.province or "").strip().casefold()==(scope.province or "").strip().casefold()]
        else:
            allowed_ids=_admin_scope_unit_ids(scope); units=[u for u in units if u.id in allowed_ids]
    try:
        with open(os.path.join(app.root_path,"static","data","rdc-administrative.json"),encoding="utf-8") as geo_file: provinces=[p["name"] for p in json.load(geo_file)["provinces"]]
    except Exception: provinces=[]
    return render_template("module.html",module="structures",title="Structures",description="Organisation nationale et territoriale conformément aux Statuts du PUNA.",units=units,provinces=provinces)

# Les deux photos historiques embarquées ne doivent plus être servies
# directement par l'application si leur fiche n'utilise plus ce portrait.
@app.route("/static/images/jean-didier-bolikango.jpg")
@app.route("/static/images/elysee-bokumwana-maposo.jpg")
def bundled_official_portrait():
    item = PartyOfficial.query.filter_by(portrait_url=request.path).order_by(PartyOfficial.id.asc()).first()
    if item is None or item.portrait_data:
        abort(404)
    if not item.active:
        if not session.get("admin_authenticated") or not _module_access("responsables") or not _official_in_scope(item):
            abort(404)
    response = send_file(os.path.join(app.root_path, "static", "images", request.path.rsplit("/", 1)[-1]),
                         mimetype="image/jpeg", max_age=0)
    response.headers["Cache-Control"] = "no-store"
    return response


@app.route("/responsables/<int:official_id>/portrait")
def official_portrait(official_id):
    official=db.session.get(PartyOfficial,official_id) or abort(404)
    if not official.active or not official.portrait_data:
        abort(404)
    response = send_file(BytesIO(official.portrait_data),mimetype=official.portrait_mimetype or "image/jpeg",max_age=0)
    response.headers["Cache-Control"] = "no-store"
    return response

@app.route("/gestion/responsables/<int:official_id>/portrait")
@admin_required
def admin_official_portrait(official_id):
    if not _module_access("responsables"):
        abort(403)
    item = db.session.get(PartyOfficial, official_id) or abort(404)
    if not _official_in_scope(item) or not item.portrait_data:
        abort(404)
    response = send_file(BytesIO(item.portrait_data), mimetype=item.portrait_mimetype or "image/jpeg", max_age=0)
    response.headers["Cache-Control"] = "no-store"
    return response


# Compatibilité avec les anciens liens de gestion utilisés dans certains profils.
@app.route("/gestion/responsables")
@app.route("/gestion/responsables/")
@admin_required
def responsables_management_compat():
    return redirect(url_for("responsables_module"))

@app.route("/responsables",methods=["GET","POST"])
@admin_required
def responsables_module():
    if not _module_access("responsables"): abort(403)
    scope=_admin_scope_record()
    if request.method=="POST":
        name=request.form.get("full_name","").strip(); title=request.form.get("title","").strip()
        member_id=request.form.get("member_id",type=int)
        member=db.session.get(MembershipApplication,member_id) if member_id else None
        unit_id=request.form.get("unit_id",type=int) or None
        unit=db.session.get(OrganizationalUnit,unit_id) if unit_id else None
        if scope and scope.scope_type!="national" and (
            (unit_id and (not unit or not _admin_scope_allows_unit(unit_id))) or
            (member_id and (not member or not _admin_scope_allows_member(member))) or
            (not unit_id and not member_id)
        ):
            abort(404)
        if member_id and (not member or member.status!="approved"):
            flash("Sélectionnez un membre dont l’adhésion est validée.","error")
        elif member and unit and unit.province and member.province!=unit.province:
            flash("Le membre doit appartenir à la même province que la structure de rattachement.","error")
        elif not title or (not name and not member):
            flash("Sélectionnez un membre ou saisissez un nom historique, puis indiquez la fonction.","error")
        else:
            if member: name=" ".join(x for x in [member.last_name,member.post_nom,member.first_name] if x)
            portrait=request.files.get("portrait")
            portrait_bytes=None
            portrait_mime=None
            if portrait and portrait.filename:
                try:
                    portrait_bytes, portrait_mime = _read_official_portrait(portrait)
                except (ValueError, OSError, Image.DecompressionBombError):
                    flash("Portrait refusé : utilisez un fichier JPG, PNG ou WEBP valide de 2 Mo maximum.","error")
                    return redirect(url_for("responsables_module"))
            item=PartyOfficial.query.filter(
                db.func.lower(db.func.trim(PartyOfficial.full_name)) == name.lower()
            ).order_by(PartyOfficial.id.asc()).first()
            if item and (not _official_in_scope(item) or not _admin_has_permission("officials.update")):
                abort(403)
            action="modification" if item else "création"
            if item is None:
                item=PartyOfficial(full_name=name,title=title,sort_order=_next_official_order())
                db.session.add(item)
            item.full_name=name
            item.title=title
            item.unit_id=unit_id
            item.member_id=member.id if member else None
            if portrait_bytes:
                item.portrait_url=""
                item.portrait_data=portrait_bytes
                item.portrait_mimetype=portrait_mime
            item.biography=request.form.get("biography","").strip()[:4000]
            item.start_date=request.form.get("start_date","").strip()[:20]
            item.end_date=request.form.get("end_date","").strip()[:20]
            if action=="création":
                item.active=True
            db.session.flush(); _audit(action,"responsable",item.id,name); db.session.commit()
            flash("Responsable mis à jour sans créer de doublon. Portrait importé." if portrait_bytes else "Responsable enregistré ou mis à jour sans nouveau portrait.","success")
        return redirect(url_for("responsables_module"))
    officials=PartyOfficial.query.order_by(PartyOfficial.active.desc(), *_official_order()).all()
    # Au niveau national, afficher aussi les fiches historiques non rattachées
    # à une structure ou à un dossier membre : elles doivent rester modifiables.
    # Les administrateurs territoriaux ne voient que leur périmètre autorisé.
    if scope and scope.scope_type!="national":
        officials=[p for p in officials if
            (p.unit_id and _admin_scope_allows_unit(p.unit_id)) or
            (not p.unit_id and p.member and _admin_scope_allows_member(p.member))]
    units=OrganizationalUnit.query.filter_by(active=True).order_by(OrganizationalUnit.province,OrganizationalUnit.name).all()
    if scope and scope.scope_type!="national":
        if scope.scope_type=="province": units=[u for u in units if (u.province or "").strip().casefold()==(scope.province or "").strip().casefold()]
        else:
            allowed_ids=_admin_scope_unit_ids(scope); units=[u for u in units if u.id in allowed_ids]
    members=_admin_scope_member_query(MembershipApplication.query.filter_by(status="approved")).order_by(MembershipApplication.province,MembershipApplication.last_name).all()
    return render_template("module.html",module="responsables",title="Responsabilités & représentation",description="Mandats, fonctions et rattachements officiels.",officials=officials,units=units,members=members,can_reorder=_admin_has_permission("officials.update") and (not scope or scope.scope_type=="national"))

@app.route("/gestion/responsables/<int:official_id>/portrait/supprimer", methods=["POST"])
@admin_required
def delete_official_portrait(official_id):
    if not _admin_has_permission("officials.delete"):
        abort(403)
    item = db.session.get(PartyOfficial, official_id) or abort(404)
    if not _official_in_scope(item):
        abort(404)
    if request.form.get("confirm_delete") != "yes":
        abort(400)
    item.portrait_data = None
    item.portrait_mimetype = None
    item.portrait_url = ""
    _remember_official_seed(item.full_name)
    # Les anciennes copies créées automatiquement par l'ancien système
    # sont gérées séparément dans la galerie.
    _audit("suppression définitive portrait", "responsable", item.id, item.full_name)
    db.session.commit()
    flash("Portrait supprimé. La fiche et sa position sont conservées.", "success")
    return redirect(url_for("responsables_module"))


@app.route("/gestion/responsables/<int:official_id>/ordre", methods=["POST"])
@admin_required
def reorder_official(official_id):
    scope = _admin_scope_record()
    if not _admin_has_permission("officials.update") or (scope and scope.scope_type != "national"):
        abort(403)
    item = db.session.get(PartyOfficial, official_id) or abort(404)
    direction = request.form.get("direction")
    if direction not in {"up", "down"} or not item.active:
        abort(400)
    officials = PartyOfficial.query.filter_by(active=True).order_by(*_official_order()).all()
    index = officials.index(item)
    other_index = index + (-1 if direction == "up" else 1)
    if 0 <= other_index < len(officials):
        other = officials[other_index]
        # The migration normally supplies each rank; support older/imported rows.
        if item.sort_order is None or other.sort_order is None or item.sort_order == other.sort_order:
            for position, official in enumerate(PartyOfficial.query.order_by(*_official_order()).all(), 1):
                official.sort_order = position
        item.sort_order, other.sort_order = other.sort_order, item.sort_order
        _audit("ordre des représentants", "responsable", item.id, item.full_name)
        db.session.commit()
    return redirect(url_for("responsables_module"))


@app.route("/parametres/representants")
@admin_required
def public_representatives_settings():
    if not _module_access("responsables"): abort(403)
    return redirect(url_for("responsables_module"))


@app.route("/activites",methods=["GET","POST"])
@admin_required
def activites_module():
    if not _module_access("activites"): abort(403)
    if request.method=="POST":
        title=request.form.get("title","").strip(); description=request.form.get("description","").strip()
        try: starts=datetime.fromisoformat(request.form.get("starts_at",""))
        except (ValueError,TypeError): starts=None
        try: ends=datetime.fromisoformat(request.form.get("ends_at","")) if request.form.get("ends_at") else None
        except (ValueError,TypeError): ends=None
        if not title or not description or starts is None: flash("Titre, description et date de début valides obligatoires.","error")
        else:
            item=PartyEvent(title=title,category=request.form.get("category","Activité")[:60],description=description[:5000],
                location=request.form.get("location","").strip()[:180],starts_at=starts,ends_at=ends,status="planned")
            db.session.add(item); db.session.flush(); _audit("création","activité",item.id,title); db.session.commit()
            flash("Activité enregistrée.","success")
        return redirect(url_for("activites_module"))
    events=PartyEvent.query.order_by(PartyEvent.starts_at.desc()).limit(200).all()
    return render_template("module.html",module="activites",title="Activités & calendrier",description="Planification, réunions, événements et suivi.",events=events)

@app.route("/actualites",methods=["GET","POST"])
@admin_required
def actualites_module():
    if not _module_access("actualites"): abort(403)
    if request.method=="POST":
        title=request.form.get("title","").strip(); summary=request.form.get("summary","").strip(); content=request.form.get("content","").strip()
        image_file=request.files.get("image_file")
        image_data=None; image_mimetype=None
        if image_file and image_file.filename:
            image_data=image_file.read(5*1024*1024+1)
            try:
                image=Image.open(BytesIO(image_data)); detected=image.format; width,height=image.size; image.verify()
                image_mimetype={"JPEG":"image/jpeg","PNG":"image/png","WEBP":"image/webp"}.get(detected)
                if len(image_data)>5*1024*1024 or not image_mimetype or width>6000 or height>6000: raise ValueError("Image non autorisée.")
            except Exception:
                flash("Image refusée : JPG, PNG ou WEBP valide de 5 Mo maximum.","error")
                return redirect(url_for("actualites_module"))
        if not image_data:
            flash("Choisissez une photo de couverture pour cette actualité.","error")
        elif not title or not summary or not content: flash("Titre, résumé et contenu sont obligatoires.","error")
        else:
            publish=request.form.get("is_published")=="yes"
            item=PartyNews(title=title,summary=summary[:500],content=content,category=request.form.get("category","Actualité")[:60],
                image_url=request.form.get("image_url","").strip()[:500],image_data=image_data,image_mimetype=image_mimetype,
                is_published=publish,published_at=datetime.now(timezone.utc) if publish else None)
            db.session.add(item); db.session.flush(); _audit("publication" if publish else "brouillon","actualité",item.id,title); db.session.commit()
            flash("Publication enregistrée.","success")
        return redirect(url_for("actualites_module"))
    news=PartyNews.query.order_by(PartyNews.created_at.desc()).limit(200).all()
    return render_template("module.html",module="actualites",title="Actualités & communiqués",description="Rédaction, validation et publication des communications officielles.",news=news)

@app.route("/documents",methods=["GET","POST"])
@admin_required
def documents_module():
    if not _module_access("documents"): abort(403)
    if request.method=="POST":
        title=request.form.get("title","").strip(); category=request.form.get("category","").strip()
        file=request.files.get("file")
        if not title or not category or not file or not file.filename: flash("Titre, catégorie et fichier obligatoires.","error")
        else:
            data=file.read(10*1024*1024+1)
            if len(data)>10*1024*1024: flash("Le document dépasse la limite de 10 Mo.","error")
            elif file.mimetype not in {"application/pdf","image/jpeg","image/png","application/vnd.openxmlformats-officedocument.wordprocessingml.document","application/msword"}:
                flash("Format accepté : PDF, JPG, PNG ou Word.","error")
            else:
                item=PartyDocument(title=title,category=category[:80],description=request.form.get("description","").strip()[:500],
                    filename=file.filename.rsplit("/",1)[-1].rsplit("\\",1)[-1][:255],mimetype=file.mimetype,file_data=data,is_public=request.form.get("is_public")=="yes")
                db.session.add(item); db.session.flush(); _audit("ajout","document",item.id,title); db.session.commit()
                flash("Document ajouté au référentiel.","success")
        return redirect(url_for("documents_module"))
    docs=PartyDocument.query.order_by(PartyDocument.uploaded_at.desc()).limit(200).all()
    return render_template("module.html",module="documents",title="Documents institutionnels",description="Classement et diffusion contrôlée des textes et archives.",docs=docs)

@app.route("/actualites/<int:news_id>/image")
def news_image(news_id):
    item=_illustrated_news().filter_by(id=news_id).first_or_404()
    if not item.is_published or not item.image_data or item.image_mimetype not in {"image/jpeg","image/png","image/webp"}:
        abort(404)
    from flask import Response
    return Response(item.image_data,mimetype=item.image_mimetype,headers={"X-Content-Type-Options":"nosniff","Cache-Control":"public, max-age=3600"})

@app.route("/documents/<int:document_id>/telecharger")
@admin_required
def download_party_document(document_id):
    if not _module_access("documents"): abort(403)
    item=db.session.get(PartyDocument,document_id) or abort(404)
    _audit("téléchargement","document",item.id,item.title)
    db.session.commit()
    from flask import Response
    return Response(item.file_data,mimetype=item.mimetype,headers={"Content-Disposition":f'attachment; filename="{item.filename}"',"X-Content-Type-Options":"nosniff","Cache-Control":"no-store, private"})

@app.route("/documents/public/<int:document_id>/telecharger")
def download_public_document(document_id):
    item=db.session.get(PartyDocument,document_id) or abort(404)
    if not item.is_public: abort(404)
    from flask import Response
    return Response(item.file_data,mimetype=item.mimetype,headers={"Content-Disposition":f'inline; filename="{item.filename}"',"X-Content-Type-Options":"nosniff","Content-Security-Policy":"default-src 'none'; sandbox"})


@app.route("/finances",methods=["GET","POST"])
@admin_required
def finances_module():
    if not _module_access("finances"): abort(403)
    if request.method=="POST":
        kind=request.form.get("entry_type","").strip().lower()
        nature=request.form.get("category","").strip()
        custom_nature=request.form.get("custom_category","").strip()[:100]
        category=custom_nature if nature=="autre" else FINANCE_NATURE_LABELS.get(nature,nature)
        member_ref=request.form.get("member_reference","").strip().upper()
        member=MembershipApplication.query.filter_by(reference=member_ref,status="approved").first() if member_ref else None
        counterparty=request.form.get("counterparty_name","").strip()[:180]
        method=request.form.get("payment_method","").strip().lower()
        description=request.form.get("description","").strip()[:500]
        try:
            amount=Decimal(request.form.get("amount","0").replace(",",".")).quantize(Decimal("0.01"))
        except (InvalidOperation,TypeError):
            amount=Decimal("0")
        errors=[]
        if kind not in {"income","expense"}: errors.append("Choisissez une recette ou une dépense.")
        if nature not in FINANCE_NATURE_LABELS: errors.append("Choisissez une nature comptable valide.")
        if nature=="autre" and not custom_nature: errors.append("Précisez la nature dans le champ libre.")
        if member_ref and not member: errors.append("Le membre sélectionné n’est pas validé ou n’existe pas.")
        if not amount.is_finite() or amount<=0: errors.append("Le montant doit être strictement positif.")
        if request.form.get("currency") not in {"CDF","USD"}: errors.append("Choisissez une devise valide.")
        if method not in {value for value,_ in FINANCE_PAYMENT_METHODS}: errors.append("Choisissez un moyen de paiement valide.")
        if not description: errors.append("La description de l’opération est obligatoire.")
        if kind=="expense" and not member and not counterparty: errors.append("Indiquez le bénéficiaire de la dépense.")
        if errors:
            for message in errors: flash(message,"error")
        else:
            if member and not counterparty:
                counterparty=(member.last_name+" "+(member.post_nom or "")+" "+member.first_name).strip()[:180]
            item=FinanceEntry(entry_type=kind,category=category[:100],description=description,
                amount=amount,currency=request.form.get("currency"),
                reference=request.form.get("reference","").strip()[:100] or None,
                member_reference=member.reference if member else None,
                counterparty_name=counterparty or None,payment_method=method)
            db.session.add(item)
            db.session.flush()
            _audit("enregistrement financier",kind,item.id,f"{category} · {amount} {item.currency}")
            db.session.commit()
            flash("Opération enregistrée dans le registre comptable.","success")
        return redirect(url_for("finances_module"))
    entries=FinanceEntry.query.order_by(FinanceEntry.occurred_at.desc()).limit(300).all()
    totals={}
    for currency in ("CDF","USD"):
        income=db.session.query(db.func.coalesce(db.func.sum(FinanceEntry.amount),0)).filter_by(entry_type="income",currency=currency,voided_at=None).scalar()
        expense=db.session.query(db.func.coalesce(db.func.sum(FinanceEntry.amount),0)).filter_by(entry_type="expense",currency=currency,voided_at=None).scalar()
        totals[currency]={"income":income,"expense":expense,"balance":income-expense}
    contributions=ContributionRequest.query.filter(~ContributionRequest.status.like("test_%")).order_by(ContributionRequest.created_at.desc()).limit(100).all()
    approved_members=MembershipApplication.query.filter_by(status="approved").order_by(
        MembershipApplication.last_name.asc(),MembershipApplication.first_name.asc()).all()
    return render_template("module.html",module="finances",title="Finances & trésorerie",
        description="Comptabilité des recettes, dépenses et cotisations, avec rattachement facultatif aux membres.",
        entries=entries,totals=totals,contributions=contributions,
        approved_members=approved_members,payment_natures=FINANCE_NATURES,
        payment_methods=FINANCE_PAYMENT_METHODS)


@app.route("/finances/operation/<int:entry_id>/modifier",methods=["POST"])
@role_required("super_admin","finances")
def edit_finance_entry(entry_id):
    if not _module_access("finances"): abort(403)
    item=db.session.get(FinanceEntry,entry_id) or abort(404)
    if item.voided_at:
        flash("Une opération annulée ne peut plus être modifiée.","error")
        return redirect(url_for("finances_module"))
    if (item.reference or "").startswith("COTISATION-"):
        flash("Cette écriture provient d'une cotisation confirmée. Corrigez-la via une écriture de régularisation, sans modifier la preuve de paiement.","error")
        return redirect(url_for("finances_module"))
    form=request.form
    kind=form.get("entry_type","")
    try: amount=Decimal(form.get("amount","0").replace(",",".")).quantize(Decimal("0.01"))
    except (InvalidOperation,TypeError): amount=Decimal("0")
    currency=form.get("currency","")
    category=form.get("category","").strip()
    description=form.get("description","").strip()
    if kind not in {"income","expense"} or not amount.is_finite() or amount<=0 or currency not in {"CDF","USD"} or not category or not description:
        flash("Vérifiez le type, le montant, la devise, la catégorie et la description.","error")
        return redirect(url_for("finances_module"))
    item.entry_type=kind; item.amount=amount; item.currency=currency
    item.category=category[:100]; item.description=description[:500]
    item.reference=form.get("reference","").strip()[:100] or None
    member_ref=form.get("member_reference","").strip().upper()
    member=MembershipApplication.query.filter_by(reference=member_ref,status="approved").first() if member_ref else None
    if member_ref and not member:
        flash("Le membre sélectionné n’est pas validé ou n’existe pas.", "error")
        return redirect(url_for("finances_module"))
    item.member_reference=member.reference if member else None
    item.counterparty_name=form.get("counterparty_name","").strip()[:180] or None
    item.payment_method=form.get("payment_method","").strip()[:32] or None
    _audit("modification écriture financière", "finance", item.id, item.reference or item.description)
    db.session.commit()
    flash("Écriture financière mise à jour.","success")
    return redirect(url_for("finances_module"))

@app.route("/finances/operation/<int:entry_id>/annuler",methods=["POST"])
@role_required("super_admin","finances")
def void_finance_entry(entry_id):
    if not _module_access("finances"): abort(403)
    item=db.session.get(FinanceEntry,entry_id) or abort(404)
    if item.voided_at:
        flash("Cette opération est déjà annulée.","error")
        return redirect(url_for("finances_module"))
    if (item.reference or "").startswith("COTISATION-"):
        flash("Cette écriture est liée à une cotisation confirmée. Utilisez une procédure de régularisation comptable.","error")
        return redirect(url_for("finances_module"))
    reason=request.form.get("reason","").strip()[:500]
    if len(reason)<8:
        flash("Un motif d'annulation d'au moins 8 caractères est obligatoire.","error")
        return redirect(url_for("finances_module"))
    item.voided_at=datetime.now(timezone.utc); item.void_reason=reason
    _audit("annulation écriture financière","finance",item.id,reason)
    db.session.commit()
    flash("Opération annulée et conservée dans l'historique. Les totaux ont été recalculés.","success")
    return redirect(url_for("finances_module"))

@app.route("/administration",methods=["GET","POST"])
@admin_required
def administration_module():
    if session.get("admin_role")!="super_admin": abort(403)
    if request.method=="POST":
        username=request.form.get("username","").strip()
        password=request.form.get("password","")
        role=request.form.get("role","")
        role_record=AdminRole.query.filter_by(slug=role,active=True).first()
        if len(username)<4 or len(password)<14 or not role_record or role=="super_admin":
            flash("Identifiant de 4 caractères minimum, mot de passe de 14 caractères minimum et rôle valide requis.","error")
        elif AdminUser.query.filter_by(username=username).first():
            flash("Cet identifiant existe déjà.","error")
        else:
            user=AdminUser(username=username,password_hash=generate_password_hash(password),role=role[:32],active=True)
            db.session.add(user); db.session.flush()
            db.session.add(AdminUserRole(user_id=user.id,role_id=role_record.id,assigned_by=session.get("admin_username","administrateur")))
            _audit("création compte","administrateur",user.id,role); db.session.commit()
            flash("Compte créé. Communiquez ses identifiants par un canal privé.","success")
        return redirect(url_for("administration_module"))
    users=AdminUser.query.order_by(AdminUser.created_at.desc()).all()
    logs=AuditLog.query.order_by(AuditLog.created_at.desc()).limit(100).all()
    roles={r.slug:r.name for r in AdminRole.query.filter_by(active=True).order_by(AdminRole.name).all() if r.slug!="super_admin"}
    role_records=AdminRole.query.filter_by(active=True).order_by(AdminRole.name).all()
    permission_catalog=AdminPermission.query.filter(AdminPermission.module!="administration").order_by(AdminPermission.module,AdminPermission.action).all()
    assigned_roles={u.id:[row[0] for row in db.session.query(AdminRole.slug).join(AdminUserRole,AdminUserRole.role_id==AdminRole.id).filter(AdminUserRole.user_id==u.id,AdminRole.active.is_(True)).all()] for u in users}
    role_permission_ids={r.id:{row[0] for row in db.session.query(AdminRolePermission.permission_id).filter_by(role_id=r.id).all()} for r in role_records}
    user_permission_overrides={u.id:{row[0]:row[1] for row in db.session.query(AdminPermission.code,AdminUserPermission.allowed).join(AdminUserPermission,AdminUserPermission.permission_id==AdminPermission.id).filter(AdminUserPermission.user_id==u.id).all()} for u in users}
    scope_records={u.id:AdminUserScope.query.filter_by(user_id=u.id).first() for u in users}
    scope_units=OrganizationalUnit.query.filter_by(active=True).order_by(OrganizationalUnit.province,OrganizationalUnit.name).all()
    scope_provinces=sorted({u.province for u in scope_units if u.province})
    return render_template("module.html",module="administration",title="Administration & sécurité",description="Gestion des comptes, rôles multiples, permissions granulaires et journal des opérations.",users=users,logs=logs,roles=roles,role_records=role_records,permission_catalog=permission_catalog,assigned_roles=assigned_roles,role_permission_ids=role_permission_ids,user_permission_overrides=user_permission_overrides,scope_records=scope_records,scope_units=scope_units,scope_provinces=scope_provinces)

@app.route("/administration/roles/creer",methods=["POST"])
@admin_required
def create_admin_role():
    if not _admin_is_superuser(): abort(403)
    name=request.form.get("name","").strip()[:120]
    description=request.form.get("description","").strip()[:500]
    import unicodedata
    normalized=unicodedata.normalize("NFKD",name.lower()).encode("ascii","ignore").decode("ascii")
    slug=re.sub(r"[^a-z0-9]+","_",normalized).strip("_")[:32]
    if not name or len(slug)<3 or AdminRole.query.filter_by(slug=slug).first():
        flash("Nom de rôle invalide ou déjà utilisé. Choisissez un autre nom.","error")
        return redirect(url_for("administration_module"))
    role=AdminRole(slug=slug,name=name,description=description,is_system=False,active=True)
    db.session.add(role); db.session.flush()
    _audit("création rôle","habilitation",role.id,f"{name} ({slug})")
    db.session.commit()
    flash("Rôle créé. Attribuez-lui maintenant ses permissions.","success")
    return redirect(url_for("administration_module"))


@app.route("/administration/roles/<int:role_id>/modifier",methods=["POST"])
@admin_required
def edit_admin_role(role_id):
    if not _admin_is_superuser(): abort(403)
    role=db.session.get(AdminRole,role_id) or abort(404)
    name=request.form.get("name","").strip()[:120]
    description=request.form.get("description","").strip()[:500]
    if not name:
        flash("Le nom du rôle est obligatoire.","error")
        return redirect(url_for("administration_module"))
    role.name=name
    role.description=description
    _audit("modification rôle","habilitation",role.id,name)
    db.session.commit()
    flash("Informations du rôle mises à jour.","success")
    return redirect(url_for("administration_module"))


@app.route("/administration/roles/<int:role_id>/statut",methods=["POST"])
@admin_required
def toggle_admin_role(role_id):
    if not _admin_is_superuser(): abort(403)
    role=db.session.get(AdminRole,role_id) or abort(404)
    if role.is_system or role.slug=="super_admin":
        flash("Les rôles système ne peuvent pas être désactivés.","error")
        return redirect(url_for("administration_module"))
    if role.active:
        assigned_count=AdminUserRole.query.filter_by(role_id=role.id).count()
        if assigned_count:
            flash("Réaffectez d’abord les comptes utilisant ce rôle avant de le désactiver.","error")
            return redirect(url_for("administration_module"))
    role.active=not role.active
    _audit("activation rôle" if role.active else "désactivation rôle","habilitation",role.id,role.name)
    db.session.commit()
    flash("Statut du rôle mis à jour.","success")
    return redirect(url_for("administration_module"))


@app.route("/administration/roles/<int:role_id>/permissions",methods=["POST"])
@admin_required
def update_admin_role_permissions(role_id):
    if not _admin_is_superuser(): abort(403)
    role=db.session.get(AdminRole,role_id) or abort(404)
    selected=set(request.form.getlist("permissions"))
    allowed={p.code:p for p in AdminPermission.query.filter(AdminPermission.module!="administration").all()}
    if not selected.issubset(allowed):
        abort(400)
    if role.slug=="intendance" and any(code.startswith("finances.") for code in selected):
        flash("L’Intendance ne peut recevoir aucune permission financière.","error")
        return redirect(url_for("administration_module"))
    if any(code.startswith("finances.") for code in selected):
        intendant_users={row[0] for row in db.session.query(AdminUserRole.user_id)
            .join(AdminRole,AdminRole.id==AdminUserRole.role_id)
            .filter(AdminRole.slug=="intendance").all()}
        assigned_users={row[0] for row in db.session.query(AdminUserRole.user_id).filter_by(role_id=role.id).all()}
        if intendant_users & assigned_users:
            flash("Ce rôle est attribué à un compte Intendance. Retirez d’abord cette fonction avant d’accorder des droits financiers.","error")
            return redirect(url_for("administration_module"))
    AdminRolePermission.query.filter_by(role_id=role.id).delete(synchronize_session=False)
    for code in selected:
        permission=allowed[code]
        db.session.add(AdminRolePermission(role_id=role.id,permission_id=permission.id))
    _audit("modification permissions rôle","habilitation",role.id,f"{role.name} · {len(selected)} permission(s)")
    db.session.commit()
    flash("Permissions du rôle mises à jour.","success")
    return redirect(url_for("administration_module"))


@app.route("/administration/comptes/<int:user_id>/roles",methods=["POST"])
@admin_required
def assign_admin_user_roles(user_id):
    if not _admin_is_superuser(): abort(403)
    user=db.session.get(AdminUser,user_id) or abort(404)
    if user.id==session.get("admin_user_id"):
        flash("Pour votre propre compte, utilisez une procédure de délégation distincte.","error")
        return redirect(url_for("administration_module"))
    role_ids=set(request.form.getlist("role_ids"))
    selected=[]
    for raw_id in role_ids:
        if not raw_id.isdigit(): abort(400)
        role=db.session.get(AdminRole,int(raw_id))
        if not role or not role.active or role.slug=="super_admin": abort(400)
        selected.append(role)
    if not selected:
        flash("Un compte doit conserver au moins un rôle actif.","error")
        return redirect(url_for("administration_module"))
    AdminUserRole.query.filter_by(user_id=user.id).delete(synchronize_session=False)
    selected_slugs={role.slug for role in selected}
    if "intendance" in selected_slugs:
        selected_ids=[role.id for role in selected]
        finance_role_permission=(db.session.query(AdminRolePermission.id)
            .join(AdminPermission,AdminPermission.id==AdminRolePermission.permission_id)
            .filter(AdminRolePermission.role_id.in_(selected_ids),AdminPermission.module=="finances").first())
        direct_finance_allow=(db.session.query(AdminUserPermission.id)
            .join(AdminPermission,AdminPermission.id==AdminUserPermission.permission_id)
            .filter(AdminUserPermission.user_id==user.id,AdminUserPermission.allowed.is_(True),AdminPermission.module=="finances").first())
        if finance_role_permission or direct_finance_allow:
            flash("Un compte Intendance ne peut recevoir aucun droit financier, même via un autre rôle ou une exception individuelle.","error")
            return redirect(url_for("administration_module"))
    for role in selected:
        db.session.add(AdminUserRole(user_id=user.id,role_id=role.id,assigned_by=session.get("admin_username","administrateur")))
    user.role=selected[0].slug[:32]
    _audit("affectation rôles multiples","administrateur",user.id,f"{user.username} · {', '.join(r.slug for r in selected)}")
    db.session.commit()
    flash("Fonctions du compte mises à jour.","success")
    return redirect(url_for("administration_module"))




@app.route("/administration/comptes/<int:user_id>/perimetre",methods=["POST"])
@admin_required
def set_admin_user_scope(user_id):
    if not _admin_is_superuser(): abort(403)
    user=db.session.get(AdminUser,user_id) or abort(404)
    if user.id==session.get("admin_user_id"): abort(403)
    scope_type=request.form.get("scope_type","national").strip().lower()
    province=request.form.get("province","").strip()[:100]
    unit_id=request.form.get("unit_id",type=int)
    if scope_type not in {"national","province","unit"}: abort(400)
    unit=db.session.get(OrganizationalUnit,unit_id) if unit_id else None
    if scope_type=="province" and not province: abort(400)
    if scope_type=="unit" and not unit: abort(400)
    if scope_type!="province": province=""
    if scope_type!="unit": unit_id=None
    scope=AdminUserScope.query.filter_by(user_id=user.id).first()
    if scope is None:
        scope=AdminUserScope(user_id=user.id); db.session.add(scope)
    scope.scope_type=scope_type; scope.province=province or None; scope.unit_id=unit_id
    scope.assigned_by=session.get("admin_username","administrateur")
    _audit("modification périmètre territorial","administrateur",user.id,
        f"{user.username} · {scope_type} · {province or (unit.name if unit else 'National')}")
    db.session.commit()
    flash("Périmètre territorial enregistré. Les accès hors périmètre sont refusés côté serveur.","success")
    return redirect(url_for("administration_module"))


@app.route("/administration/comptes/<int:user_id>/permission",methods=["POST"])
@admin_required
def set_admin_user_permission(user_id):
    if not _admin_is_superuser(): abort(403)
    user=db.session.get(AdminUser,user_id) or abort(404)
    if user.id==session.get("admin_user_id"): abort(403)
    code=request.form.get("permission","")
    effect=request.form.get("effect","")
    permission=AdminPermission.query.filter_by(code=code).first()
    if not permission or permission.module=="administration" or effect not in {"allow","deny","inherit"}:
        abort(400)
    if permission.module=="finances" and effect=="allow" and db.session.query(AdminUserRole.id).join(AdminRole,AdminRole.id==AdminUserRole.role_id).filter(AdminUserRole.user_id==user.id,AdminRole.slug=="intendance").first():
        flash("L’Intendance ne peut pas recevoir d’autorisation financière individuelle.","error")
        return redirect(url_for("administration_module"))
    existing=AdminUserPermission.query.filter_by(user_id=user.id,permission_id=permission.id).first()
    if effect=="inherit":
        if existing: db.session.delete(existing)
    elif existing:
        existing.allowed=(effect=="allow")
        existing.assigned_by=session.get("admin_username","administrateur")
    else:
        db.session.add(AdminUserPermission(user_id=user.id,permission_id=permission.id,allowed=(effect=="allow"),assigned_by=session.get("admin_username","administrateur")))
    _audit("permission individuelle","administrateur",user.id,f"{user.username} · {code} · {effect}")
    db.session.commit()
    flash("Permission individuelle enregistrée.","success")
    return redirect(url_for("administration_module"))


@app.route("/administration/comptes/<int:user_id>/statut",methods=["POST"])
@admin_required
def toggle_admin_user(user_id):
    if session.get("admin_role")!="super_admin": abort(403)
    user=db.session.get(AdminUser,user_id) or abort(404)
    if session.get("admin_user_id")==user.id:
        flash("Vous ne pouvez pas désactiver votre propre compte pendant cette session.","error")
        return redirect(url_for("administration_module"))
    user.active=not user.active
    _audit("activation compte" if user.active else "désactivation compte","administrateur",user.id,user.username)
    db.session.commit()
    flash("Statut du compte mis à jour.","success")
    return redirect(url_for("administration_module"))


@app.route("/administration/comptes/<int:user_id>/modifier",methods=["POST"])
@admin_required
def edit_admin_user(user_id):
    if session.get("admin_role")!="super_admin": abort(403)
    user=db.session.get(AdminUser,user_id) or abort(404)
    if user.id==session.get("admin_user_id"):
        flash("Utilisez Mon profil pour modifier votre propre compte.","error")
        return redirect(url_for("administration_module"))
    role=request.form.get("role","").strip()
    role_record=AdminRole.query.filter_by(slug=role,active=True).first()
    if not role_record or role=="super_admin":
        flash("Rôle non autorisé.","error")
        return redirect(url_for("administration_module"))
    user.role=role[:32]
    if not AdminUserRole.query.filter_by(user_id=user.id,role_id=role_record.id).first():
        db.session.add(AdminUserRole(user_id=user.id,role_id=role_record.id,assigned_by=session.get("admin_username","administrateur")))
    _audit("modification habilitation","administrateur",user.id,f"{user.username} · {role}")
    db.session.commit()
    flash("Rôle principal mis à jour. Les autres fonctions déjà attribuées sont conservées.","success")
    return redirect(url_for("administration_module"))

@app.route("/membres/<reference>/modifier",methods=["POST"])
@role_required("super_admin","secretariat","organisation")
def edit_membership_application(reference):
    member=MembershipApplication.query.filter_by(reference=reference).first_or_404()
    if not _admin_scope_allows_member(member): abort(404)
    fields={
      "first_name":(100,True),"last_name":(120,True),"post_nom":(120,False),
      "phone":(40,True),"email":(180,False),"province":(100,True),
      "city":(100,True),"territory":(120,False),"physical_address":(255,False),
      "current_district":(120,False),"current_territory":(120,False),"current_commune":(120,False),"current_locality":(160,False),
      "origin_province":(100,False),"origin_district":(120,False),"origin_territory":(120,False),"origin_commune":(120,False),"origin_locality":(160,False)
    }
    changes=[]
    for field,(limit,required) in fields.items():
        value=request.form.get(field,"").strip()
        if required and not value:
            flash("Les champs obligatoires du dossier doivent être renseignés.","error")
            return redirect(url_for("gestion_membres"))
        setattr(member,field,value[:limit] or None if not required else value[:limit])
        changes.append(field)
    _audit("modification dossier membre","adhésion",member.id,f"{member.reference} · {', '.join(changes)}")
    db.session.commit()
    flash("Dossier du membre mis à jour. La référence et le numéro de membre sont conservés.","success")
    return redirect(url_for("gestion_membres"))

@app.route("/gestion/<entity>/<int:item_id>/modifier",methods=["POST"])
@admin_required
def edit_module_record(entity,item_id):
    models={"structures":OrganizationalUnit,"responsables":PartyOfficial,"activites":PartyEvent,"actualites":PartyNews,"documents":PartyDocument}
    if entity not in models or not _module_access(entity): abort(403)
    item=db.session.get(models[entity],item_id) or abort(404)
    if entity=="structures" and not _admin_scope_allows_unit(item.id): abort(404)
    if entity=="responsables" and _admin_scope_record() and _admin_scope_record().scope_type!="national" and not ((item.unit_id and _admin_scope_allows_unit(item.unit_id)) or (not item.unit_id and item.member and _admin_scope_allows_member(item.member))): abort(404)
    form=request.form
    if entity=="structures":
        name=form.get("name","").strip(); level=form.get("level","").strip()
        parent_id=form.get("parent_id",type=int) or None
        if not name or level not in {"national","province","federation","section","cellule","comite_executif_provincial","comite_urbain","comite_communal_territorial","comite_secteurs_cites","comite_groupements_quartiers_localites"} or parent_id==item.id:
            flash("Vérifiez le nom, le niveau et le rattachement de la structure.","error")
            return redirect(url_for("structures_module"))
        new_province=form.get("province","").strip()[:100]
        if not _admin_scope_allows_province(new_province) or (parent_id and not _admin_scope_allows_unit(parent_id)): abort(403)
        scope=_admin_scope_record()
        if scope and scope.scope_type=="unit" and not parent_id: abort(403)
        item.name=name; item.level=level; item.province=new_province
        item.location=form.get("location","").strip()[:180]; item.description=form.get("description","").strip()[:2000]; item.parent_id=parent_id
    elif entity=="responsables":
        name=form.get("full_name","").strip(); title=form.get("title","").strip()
        member_id=form.get("member_id",type=int)
        member=db.session.get(MembershipApplication,member_id) if member_id else None
        unit_id=form.get("unit_id",type=int) or None
        unit=db.session.get(OrganizationalUnit,unit_id) if unit_id else None
        scope=_admin_scope_record()
        if scope and scope.scope_type!="national" and (
            (unit_id and (not unit or not _admin_scope_allows_unit(unit_id))) or
            (member_id and (not member or not _admin_scope_allows_member(member))) or
            (not unit_id and not member_id)
        ):
            abort(404)
        if not title or (member_id and (not member or member.status!="approved")) or (not name and not member):
            flash("Sélectionnez un membre validé ou conservez un nom historique, et indiquez la fonction.","error"); return redirect(url_for("responsables_module"))
        if member and unit and unit.province and member.province!=unit.province:
            flash("Le membre et la structure doivent relever de la même province.","error"); return redirect(url_for("responsables_module"))
        if member: name=" ".join(x for x in [member.last_name,member.post_nom,member.first_name] if x)
        portrait=request.files.get("portrait")
        if portrait and portrait.filename:
            try:
                portrait_bytes, portrait_mime = _read_official_portrait(portrait)
            except (ValueError, OSError, Image.DecompressionBombError):
                flash("Portrait refusé : JPG, PNG ou WEBP valide de 2 Mo maximum.","error")
                return redirect(url_for("responsables_module"))
            item.portrait_data=portrait_bytes
            item.portrait_mimetype=portrait_mime
            item.portrait_url=""
        _remember_official_seed(item.full_name)
        item.full_name=name; item.title=title; item.unit_id=unit_id; item.member_id=member.id if member else None
        item.biography=form.get("biography","").strip()[:4000]
        item.start_date=form.get("start_date","").strip()[:20]; item.end_date=form.get("end_date","").strip()[:20]
    elif entity=="activites":
        try: starts=datetime.fromisoformat(form.get("starts_at",""))
        except (ValueError,TypeError): starts=None
        try: ends=datetime.fromisoformat(form.get("ends_at","")) if form.get("ends_at") else None
        except (ValueError,TypeError): ends=None
        title=form.get("title","").strip(); description=form.get("description","").strip()
        if not title or not description or starts is None: flash("Titre, description et date valides obligatoires.","error"); return redirect(url_for("activites_module"))
        item.title=title; item.category=form.get("category","Activité")[:60]; item.description=description[:5000]
        item.location=form.get("location","").strip()[:180]; item.starts_at=starts; item.ends_at=ends
    elif entity=="actualites":
        title=form.get("title","").strip(); summary=form.get("summary","").strip(); content=form.get("content","").strip()
        if not title or not summary or not content: flash("Titre, résumé et contenu obligatoires.","error"); return redirect(url_for("actualites_module"))
        publish=form.get("is_published")=="yes"
        item.title=title; item.summary=summary[:500]; item.content=content[:20000]
        item.category=form.get("category","Actualité")[:60]
        replacement=request.files.get("image_file")
        if replacement and replacement.filename:
            data=replacement.read(5*1024*1024+1)
            try:
                image=Image.open(BytesIO(data)); detected=image.format; width,height=image.size; image.verify()
                mimetype={"JPEG":"image/jpeg","PNG":"image/png","WEBP":"image/webp"}.get(detected)
                if len(data)>5*1024*1024 or not mimetype or width>6000 or height>6000: raise ValueError("Image non autorisée.")
            except Exception:
                flash("Image refusée : JPG, PNG ou WEBP valide de 5 Mo maximum.","error")
                return redirect(url_for("actualites_module"))
            item.image_data=data; item.image_mimetype=mimetype; item.image_url=None
        elif not item.image_data:
            if not (item.image_url or "").startswith("https://"):
                db.session.rollback()
                flash("Ajoutez une image avant d’enregistrer cette actualité.","error")
                return redirect(url_for("actualites_module"))
        item.is_published=publish; item.published_at=(item.published_at or datetime.now(timezone.utc)) if publish else None
    elif entity=="documents":
        title=form.get("title","").strip(); category=form.get("category","").strip()
        if not title or not category: flash("Titre et catégorie obligatoires.","error"); return redirect(url_for("documents_module"))
        item.title=title; item.category=category[:80]; item.description=form.get("description","").strip()[:500]
        item.is_public=form.get("is_public")=="yes"
        replacement=request.files.get("file")
        if replacement and replacement.filename:
            data=replacement.read(10*1024*1024+1)
            allowed={"application/pdf","image/jpeg","image/png","application/vnd.openxmlformats-officedocument.wordprocessingml.document","application/msword"}
            if len(data)>10*1024*1024 or replacement.mimetype not in allowed:
                flash("Nouveau fichier refusé : PDF, JPG, PNG ou Word de 10 Mo maximum.","error")
                return redirect(url_for("documents_module"))
            item.file_data=data; item.mimetype=replacement.mimetype
            item.filename=replacement.filename.rsplit("/",1)[-1].rsplit("\\",1)[-1][:255]
    _audit("modification",entity,item.id,getattr(item,"title",getattr(item,"name",getattr(item,"full_name",""))))
    db.session.commit()
    flash("Modification enregistrée.","success")
    return redirect(url_for({"structures":"structures_module","responsables":"responsables_module","activites":"activites_module","actualites":"actualites_module","documents":"documents_module"}[entity]))

@app.route("/gestion/<entity>/<int:item_id>/archiver",methods=["POST"])
@admin_required
def archive_module_record(entity,item_id):
    models={"structures":OrganizationalUnit,"responsables":PartyOfficial,"activites":PartyEvent,"actualites":PartyNews,"documents":PartyDocument}
    role_map={"structures":{"super_admin","secretariat","organisation"},"responsables":{"super_admin","secretariat","organisation"},"activites":{"super_admin","secretariat","organisation","communication"},"actualites":{"super_admin","secretariat","communication"},"documents":{"super_admin","secretariat","communication"}}
    if entity not in models or session.get("admin_role","super_admin") not in role_map.get(entity,set()): abort(403)
    if not _module_access(entity): abort(403)
    item=db.session.get(models[entity],item_id) or abort(404)
    if entity=="structures" and not _admin_scope_allows_unit(item.id): abort(404)
    if entity=="responsables" and _admin_scope_record() and _admin_scope_record().scope_type!="national" and not ((item.unit_id and _admin_scope_allows_unit(item.unit_id)) or (not item.unit_id and item.member and _admin_scope_allows_member(item.member))): abort(404)
    label=(getattr(item,"name",None) or getattr(item,"title",None) or getattr(item,"full_name",None) or str(item_id))[:240]
    if not AdminTrashEntry.query.filter_by(entity=entity,item_id=item_id).first():
        db.session.add(AdminTrashEntry(entity=entity,item_id=item_id,label=label,deleted_by=session.get("admin_username","administrateur")))
    if entity in {"structures","responsables"}: item.active=False
    elif entity=="activites": item.status="cancelled"
    elif entity=="actualites": item.is_published=False
    elif entity=="documents": item.is_public=False
    _audit("archivage",entity,item.id)
    db.session.commit()
    flash("Élément archivé ou retiré de la publication.","success")
    return redirect(url_for({"structures":"structures_module","responsables":"responsables_module","activites":"activites_module","actualites":"actualites_module","documents":"documents_module"}[entity]))



@app.route("/gestion/<entity>/<int:item_id>/restaurer",methods=["POST"])
@admin_required
def restore_module_record(entity,item_id):
    models={"structures":OrganizationalUnit,"responsables":PartyOfficial,"activites":PartyEvent,"actualites":PartyNews,"documents":PartyDocument}
    role_map={"structures":{"super_admin","secretariat","organisation"},"responsables":{"super_admin","secretariat","organisation"},"activites":{"super_admin","secretariat","organisation","communication"},"actualites":{"super_admin","secretariat","communication"},"documents":{"super_admin","secretariat","communication"}}
    if entity not in models or session.get("admin_role","super_admin") not in role_map.get(entity,set()): abort(403)
    if not _module_access(entity): abort(403)
    item=db.session.get(models[entity],item_id) or abort(404)
    if entity=="structures" and not _admin_scope_allows_unit(item.id): abort(404)
    if entity=="responsables" and _admin_scope_record() and _admin_scope_record().scope_type!="national" and not ((item.unit_id and _admin_scope_allows_unit(item.unit_id)) or (not item.unit_id and item.member and _admin_scope_allows_member(item.member))): abort(404)
    if entity in {"structures","responsables"}: item.active=True
    elif entity=="activites":
        if item.status=="cancelled": item.status="planned"
    elif entity=="actualites":
        item.is_published=False; item.published_at=None
    elif entity=="documents": item.is_public=False
    trash=AdminTrashEntry.query.filter_by(entity=entity,item_id=item_id).first()
    if trash: db.session.delete(trash)
    _audit("restauration",entity,item.id)
    db.session.commit()
    flash("Élément restauré dans le référentiel. Sa visibilité publique reste désactivée.","success")
    return redirect(url_for({"structures":"structures_module","responsables":"responsables_module","activites":"activites_module","actualites":"actualites_module","documents":"documents_module"}[entity]))

TRASH_MODELS={"structures":OrganizationalUnit,"responsables":PartyOfficial,"activites":PartyEvent,"actualites":PartyNews,"documents":PartyDocument}

@app.route("/corbeille",methods=["GET"])
@role_required("super_admin")
def admin_trash():
    entries=AdminTrashEntry.query.order_by(AdminTrashEntry.deleted_at.desc()).all()
    return render_template("admin_trash.html",entries=entries)

@app.route("/corbeille/<int:entry_id>/restaurer",methods=["POST"])
@role_required("super_admin")
def admin_trash_restore(entry_id):
    entry=db.session.get(AdminTrashEntry,entry_id) or abort(404)
    model=TRASH_MODELS.get(entry.entity)
    if model is None: abort(400)
    item=db.session.get(model,entry.item_id)
    if item is None:
        db.session.delete(entry); db.session.commit()
        flash("Élément source introuvable; entrée retirée de la corbeille.","warning")
        return redirect(url_for("admin_trash"))
    if entry.entity in {"structures","responsables"}: item.active=True
    elif entry.entity=="activites" and item.status=="cancelled": item.status="planned"
    elif entry.entity=="actualites": item.is_published=False; item.published_at=None
    elif entry.entity=="documents": item.is_public=False
    db.session.delete(entry); _audit("restauration",entry.entity,item.id,"Depuis la corbeille")
    db.session.commit(); flash("Élément restauré.","success")
    return redirect(url_for("admin_trash"))

@app.route("/corbeille/<int:entry_id>/supprimer",methods=["POST"])
@role_required("super_admin")
def admin_trash_delete(entry_id):
    entry=db.session.get(AdminTrashEntry,entry_id) or abort(404)
    model=TRASH_MODELS.get(entry.entity)
    if model is None: abort(400)
    item=db.session.get(model,entry.item_id)
    if item is not None:
        if entry.entity == "responsables":
            _remember_official_seed(item.full_name)
        db.session.delete(item)
    _audit("suppression définitive",entry.entity,entry.item_id,entry.label)
    db.session.delete(entry); db.session.commit()
    flash("Suppression définitive effectuée.","success")
    return redirect(url_for("admin_trash"))

@app.route("/corbeille/vider",methods=["POST"])
@role_required("super_admin")
def admin_trash_empty():
    entries=AdminTrashEntry.query.all()
    for entry in entries:
        model=TRASH_MODELS.get(entry.entity)
        if model:
            item=db.session.get(model,entry.item_id)
            if item is not None:
                if entry.entity == "responsables":
                    _remember_official_seed(item.full_name)
                db.session.delete(item)
        _audit("suppression définitive",entry.entity,entry.item_id,entry.label)
        db.session.delete(entry)
    db.session.commit(); flash("Corbeille vidée définitivement.","success")
    return redirect(url_for("admin_trash"))

@app.route("/audit",methods=["GET"])
@role_required("super_admin")
def audit_center():
    page=max(request.args.get("page",1,type=int),1)
    per_page=40
    q=(request.args.get("q") or "").strip()[:120]
    action=(request.args.get("action") or "").strip()[:80]
    entity=(request.args.get("entity") or "").strip()[:80]
    query=AuditLog.query
    if q:
        like="%"+q+"%"
        query=query.filter(db.or_(AuditLog.actor.ilike(like),AuditLog.action.ilike(like),
            AuditLog.entity.ilike(like),AuditLog.entity_id.ilike(like),AuditLog.detail.ilike(like)))
    if action: query=query.filter_by(action=action)
    if entity: query=query.filter_by(entity=entity)
    total=query.count()
    rows=query.order_by(AuditLog.created_at.desc(),AuditLog.id.desc()).offset((page-1)*per_page).limit(per_page).all()
    actions=[r[0] for r in db.session.query(AuditLog.action).distinct().order_by(AuditLog.action).all()]
    entities=[r[0] for r in db.session.query(AuditLog.entity).distinct().order_by(AuditLog.entity).all()]
    stats={"total":AuditLog.query.count(),
        "actors":db.session.query(db.func.count(db.distinct(AuditLog.actor))).scalar() or 0,
        "today":AuditLog.query.filter(db.func.date(AuditLog.created_at)==date.today()).count(),
        "visible":total}
    return render_template("audit_center.html",rows=rows,stats=stats,q=q,selected_action=action,
        selected_entity=entity,actions=actions,entities=entities,page=page,per_page=per_page,total=total)

@app.route("/<section>",methods=["GET"])
@admin_required
def section(section):
    if section in {"structures","responsables","activites","actualites","documents","finances","administration"}:
        return redirect(url_for(section+"_module"))
    titles={"membres":("Membres","Dossiers, statuts et cartes de membre.")}
    if section not in titles: abort(404)
    return render_template("module.html",module=section,title=titles[section][0],description=titles[section][1])


if __name__=="__main__": app.run(debug=os.environ.get("FLASK_DEBUG")=="1")
