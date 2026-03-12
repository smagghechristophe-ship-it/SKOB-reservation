
import os
import json
from datetime import datetime, time
from uuid import uuid4
from flask import Flask, render_template, request, redirect, url_for, flash, session, jsonify, make_response, send_file
from flask_sqlalchemy import SQLAlchemy
from pywebpush import webpush, WebPushException
from dotenv import load_dotenv

load_dotenv()

BASE_DIR = os.path.abspath(os.path.dirname(__file__))
app = Flask(__name__)
app.config['SQLALCHEMY_DATABASE_URI'] = 'sqlite:///' + os.path.join(BASE_DIR, 'skob_v2.db')
app.config['SQLALCHEMY_TRACK_MODIFICATIONS'] = False
app.config['SECRET_KEY'] = os.environ.get('SECRET_KEY', 'dev-secret')

RESTAURANT_NAME = os.environ.get('RESTAURANT_NAME', 'SKOB')
ADMIN_PASSWORD = os.environ.get('ADMIN_PASSWORD', 'admin')

# VAPID keys
VAPID_PUBLIC = os.environ.get('VAPID_PUBLIC_KEY') or open(os.path.join(BASE_DIR, 'push_keys', 'vapid_public.txt')).read().strip()
VAPID_PRIVATE_PEM_PATH = os.environ.get('VAPID_PRIVATE_PEM_PATH') or os.path.join(BASE_DIR, 'push_keys', 'vapid_private.pem')
VAPID_CLAIMS = {"sub": "mailto:admin@example.com"}

# DB
db = SQLAlchemy(app)

class Reservation(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    client_id = db.Column(db.String(64))
    nom = db.Column(db.String(100), nullable=False)
    telephone = db.Column(db.String(32))
    date = db.Column(db.Date, nullable=False)
    heure = db.Column(db.Time, nullable=False)
    personnes = db.Column(db.Integer, nullable=False)
    message = db.Column(db.Text)
    statut = db.Column(db.String(32), default='en_attente')
    created_at = db.Column(db.DateTime, default=datetime.utcnow)

class Message(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    reservation_id = db.Column(db.Integer, db.ForeignKey('reservation.id'))
    direction = db.Column(db.String(8))  # in/out
    body = db.Column(db.Text)
    at = db.Column(db.DateTime, default=datetime.utcnow)

class Subscription(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    endpoint = db.Column(db.Text, unique=True, nullable=False)
    p256dh = db.Column(db.String(255))
    auth = db.Column(db.String(255))
    role = db.Column(db.String(16))  # 'client' or 'staff'
    client_id = db.Column(db.String(64))
    active = db.Column(db.Boolean, default=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)

class Setting(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    key = db.Column(db.String(64), unique=True)
    value = db.Column(db.Text)  # JSON string

with app.app_context():
    db.create_all()
    # defaults
    if not Setting.query.filter_by(key='messages').first():
        defaults = {
            'confirmation': "Bonjour {{nom}}, votre réservation chez {{restaurant}} le {{date}} à {{heure}} pour {{personnes}} personne(s) est bien enregistrée.",
            'auto_reply': "Merci pour votre message. L'équipe {{restaurant}} vous répondra rapidement.",
            'staff_alert_new': "Nouvelle résa: {{nom}} – {{personnes}}p – {{date}} {{heure}}"
        }
        db.session.add(Setting(key='messages', value=json.dumps(defaults)))
    if not Setting.query.filter_by(key='opening_hours').first():
        hours = {
            'lundi': None,
            'mardi': ['12:00-14:00','19:00-22:00'],
            'mercredi': ['12:00-14:00','19:00-22:00'],
            'jeudi': ['12:00-14:00','19:00-22:00'],
            'vendredi': ['12:00-14:00','19:00-23:00'],
            'samedi': ['12:00-15:00','19:00-23:00'],
            'dimanche': ['12:00-15:00']
        }
        db.session.add(Setting(key='opening_hours', value=json.dumps(hours)))
    db.session.commit()

# utils

def get_msg_templates():
    s = Setting.query.filter_by(key='messages').first()
    return json.loads(s.value) if s else {}

def get_opening_hours():
    s = Setting.query.filter_by(key='opening_hours').first()
    return json.loads(s.value) if s else {}


def in_opening_hours(day_name: str, hhmm: str) -> bool:
    hours = get_opening_hours()
    slots = hours.get(day_name)
    if not slots:
        return False
    h = hhmm
    for slot in slots:
        try:
            start, end = slot.split('-')
            if start <= h <= end:
                return True
        except Exception:
            continue
    return False


def render_template_text(tpl: str, **kwargs):
    out = tpl
    for k, v in kwargs.items():
        out = out.replace('{{' + k + '}}', str(v))
    return out


def send_push(subscription, payload: dict):
    try:
        webpush(
            subscription_info={
                "endpoint": subscription.endpoint,
                "keys": {"p256dh": subscription.p256dh, "auth": subscription.auth}
            },
            data=json.dumps(payload),
            vapid_private_key=VAPID_PRIVATE_PEM_PATH,
            vapid_claims=VAPID_CLAIMS
        )
    except WebPushException as ex:
        # deactivate if gone
        if getattr(ex, 'response', None) and ex.response is not None and ex.response.status_code in (404, 410):
            subscription.active = False
            db.session.commit()
        else:
            print('WebPush error:', ex)


def push_to_client(client_id: str, title: str, body: str, url: str = '/client'):
    subs = Subscription.query.filter_by(role='client', client_id=client_id, active=True).all()
    for s in subs:
        send_push(s, {'title': title, 'body': body, 'data': {'url': url}})


def push_to_staff(title: str, body: str, url: str = '/admin'):
    subs = Subscription.query.filter_by(role='staff', active=True).all()
    for s in subs:
        send_push(s, {'title': title, 'body': body, 'data': {'url': url}})

# routes
@app.get('/')
def index():
    return render_template('index.html', restaurant_name=RESTAURANT_NAME, vapid_public=VAPID_PUBLIC)

@app.post('/reserve')
def reserve():
    nom = request.form.get('nom','').strip()
    tel = request.form.get('telephone','').strip()
    date_str = request.form.get('date')
    heure_str = request.form.get('heure')
    personnes = int(request.form.get('personnes','1'))
    message_cl = request.form.get('message','').strip()
    client_id = request.cookies.get('client_id') or request.form.get('client_id') or str(uuid4())

    if not (nom and date_str and heure_str):
        flash('Veuillez compléter tous les champs obligatoires.', 'error')
        return redirect(url_for('index'))

    try:
        d = datetime.strptime(date_str, '%Y-%m-%d').date()
        t = datetime.strptime(heure_str, '%H:%M').time()
    except ValueError:
        flash('Date ou heure invalide.', 'error')
        return redirect(url_for('index'))

    jour = d.strftime('%A').lower()
    jour_fr = {
        'monday':'lundi','tuesday':'mardi','wednesday':'mercredi','thursday':'jeudi',
        'friday':'vendredi','saturday':'samedi','sunday':'dimanche'
    }.get(jour, jour)

    if not in_opening_hours(jour_fr, t.strftime('%H:%M')):
        flash("L'horaire choisi est en dehors des heures d'ouverture.", 'error')
        resp = redirect(url_for('index'))
        resp.set_cookie('client_id', client_id, max_age=60*60*24*365)
        return resp

    resa = Reservation(client_id=client_id, nom=nom, telephone=tel, date=d, heure=t, personnes=personnes, message=message_cl)
    db.session.add(resa)
    db.session.commit()

    # push notifications
    msgs = get_msg_templates()
    body_client = render_template_text(msgs.get('confirmation',''), nom=nom, restaurant=RESTAURANT_NAME,
                                       date=d.strftime('%d/%m/%Y'), heure=t.strftime('%H:%M'), personnes=personnes)
    push_to_client(client_id, f"{RESTAURANT_NAME} — Confirmation", body_client, url='/client')

    body_staff = render_template_text(msgs.get('staff_alert_new',''), nom=nom, date=d.strftime('%d/%m'), heure=t.strftime('%H:%M'), personnes=personnes)
    push_to_staff(f"{RESTAURANT_NAME} — Nouvelle réservation", body_staff, url='/admin')

    flash('Réservation envoyée. Vous recevrez une notification de confirmation.', 'success')
    resp = redirect(url_for('client_portal'))
    resp.set_cookie('client_id', client_id, max_age=60*60*24*365)
    return resp

@app.get('/client')
def client_portal():
    client_id = request.cookies.get('client_id')
    if not client_id:
        flash('Pas de profil client. Faites une réservation ou acceptez les notifications.', 'error')
        return redirect(url_for('index'))
    resas = Reservation.query.filter_by(client_id=client_id).order_by(Reservation.date.desc(), Reservation.heure.desc()).all()
    return render_template('client_portal.html', reservations=resas, restaurant_name=RESTAURANT_NAME, vapid_public=VAPID_PUBLIC)

# Admin auth
@app.get('/admin/login')
def admin_login_form():
    return render_template('login.html', restaurant_name=RESTAURANT_NAME)

@app.post('/admin/login')
def admin_login():
    pwd = request.form.get('password','')
    if pwd == ADMIN_PASSWORD:
        session['admin'] = True
        return redirect(url_for('admin'))
    flash('Mot de passe incorrect.', 'error')
    return redirect(url_for('admin_login_form'))

@app.get('/admin/logout')
def admin_logout():
    session.pop('admin', None)
    return redirect(url_for('admin_login_form'))

@app.get('/admin')
def admin():
    if not session.get('admin'):
        return redirect(url_for('admin_login_form'))
    resas = Reservation.query.order_by(Reservation.date.desc(), Reservation.heure.desc()).all()
    return render_template('admin.html', reservations=resas, restaurant_name=RESTAURANT_NAME, vapid_public=VAPID_PUBLIC)

@app.post('/admin/repondre/<int:rid>')
def repondre(rid):
    if not session.get('admin'):
        return redirect(url_for('admin_login_form'))
    resa = Reservation.query.get_or_404(rid)
    body = request.form.get('reponse','').strip()
    if not body:
        flash('Message vide.', 'error')
        return redirect(url_for('admin'))
    msg = Message(reservation_id=resa.id, direction='out', body=body)
    db.session.add(msg)
    db.session.commit()
    push_to_client(resa.client_id, f"{RESTAURANT_NAME}", body, url='/client')
    flash('Notification envoyée au client.', 'success')
    return redirect(url_for('admin'))

@app.get('/admin/settings')
def settings_form():
    if not session.get('admin'):
        return redirect(url_for('admin_login_form'))
    msgs = get_msg_templates()
    hours = get_opening_hours()
    return render_template('settings.html', messages=msgs, hours=hours, restaurant_name=RESTAURANT_NAME)

@app.post('/admin/settings')
def save_settings():
    if not session.get('admin'):
        return redirect(url_for('admin_login_form'))
    msgs = json.loads(request.form.get('messages_json','{}'))
    hours = json.loads(request.form.get('hours_json','{}'))
    sm = Setting.query.filter_by(key='messages').first()
    sh = Setting.query.filter_by(key='opening_hours').first()
    sm.value = json.dumps(msgs)
    sh.value = json.dumps(hours)
    db.session.commit()
    flash('Paramètres enregistrés.', 'success')
    return redirect(url_for('settings_form'))

# Push subscription endpoints
@app.post('/api/subscribe')
def subscribe():
    data = request.get_json(force=True)
    endpoint = data.get('endpoint')
    keys = data.get('keys', {})
    role = data.get('role')
    client_id = data.get('client_id')
    if not endpoint:
        return jsonify({'ok': False}), 400
    sub = Subscription.query.filter_by(endpoint=endpoint).first()
    if not sub:
        sub = Subscription(endpoint=endpoint)
    sub.p256dh = keys.get('p256dh')
    sub.auth = keys.get('auth')
    sub.role = role
    sub.client_id = client_id
    sub.active = True
    db.session.add(sub)
    db.session.commit()
    resp = {'ok': True}
    return jsonify(resp)

@app.post('/api/unsubscribe')
def unsubscribe():
    data = request.get_json(force=True)
    endpoint = data.get('endpoint')
    if not endpoint:
        return jsonify({'ok': False}), 400
    sub = Subscription.query.filter_by(endpoint=endpoint).first()
    if sub:
        sub.active = False
        db.session.commit()
    return jsonify({'ok': True})

# Static files for PWA
@app.get('/manifest.json')
def manifest():
    from os.path import join, dirname
    path = join(dirname(__file__), 'manifest.json')
    return send_file(path, mimetype='application/manifest+json')

@app.get('/service-worker.js')
def sw():
    resp = make_response(open(os.path.join(BASE_DIR, 'service-worker.js')).read())
    resp.headers['Content-Type'] = 'text/javascript'
    return resp

if __name__ == '__main__':
    app.run(debug=True)
