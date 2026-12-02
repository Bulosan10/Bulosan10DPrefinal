import os
import secrets
import requests as req
import base64
import random
import string
from flask import Flask, render_template, request, redirect, url_for, session, flash, jsonify
from werkzeug.utils import secure_filename
import sqlite3
from datetime import datetime

# Load .env file if present (local development)
try:
    with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), '.env')) as _f:
        for _line in _f:
            _line = _line.strip()
            if _line and not _line.startswith('#') and '=' in _line:
                _k, _v = _line.split('=', 1)
                os.environ.setdefault(_k.strip(), _v.strip())
except FileNotFoundError:
    pass

app = Flask(__name__, static_folder='Static')
app.secret_key = 'apex_predator_secret'
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
app.config['UPLOAD_FOLDER'] = os.path.join(BASE_DIR, 'Static', 'uploads')
app.config['ALLOWED_EXTENSIONS'] = {'png', 'jpg', 'jpeg', 'gif', 'webp'}

PAYMONGO_SECRET_KEY = os.environ.get('PAYMONGO_SECRET_KEY', '')

os.makedirs(app.config['UPLOAD_FOLDER'], exist_ok=True)


def allowed_file(filename):
    return '.' in filename and filename.rsplit('.', 1)[1].lower() in app.config['ALLOWED_EXTENSIONS']


def get_db_connection():
    db_path = os.path.join(BASE_DIR, 'MyBigApex.db')
    # Ensure the directory exists and is writable before connecting
    db_dir = os.path.dirname(db_path)
    os.makedirs(db_dir, exist_ok=True)
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    return conn


def init_db():
    conn = get_db_connection()

    conn.execute('''
        CREATE TABLE IF NOT EXISTS users (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            first_name TEXT NOT NULL,
            last_name TEXT NOT NULL,
            email TEXT UNIQUE NOT NULL,
            password TEXT NOT NULL,
            profile_pic TEXT
        )
    ''')
    conn.execute('''
        CREATE TABLE IF NOT EXISTS transactions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            item TEXT NOT NULL,
            event_date TEXT NOT NULL,
            venue TEXT NOT NULL,
            ticket_type TEXT NOT NULL,
            seat_label TEXT,
            event_id TEXT,
            quantity INTEGER NOT NULL DEFAULT 1,
            price REAL NOT NULL,
            date TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'Confirmed',
            reference TEXT,
            FOREIGN KEY (user_id) REFERENCES users(id)
        )
    ''')
    conn.execute('''
        CREATE TABLE IF NOT EXISTS contact_messages (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL,
            email TEXT NOT NULL,
            phone TEXT,
            subject TEXT NOT NULL,
            message TEXT NOT NULL,
            userID INTEGER REFERENCES users(id),
            refund_ref TEXT REFERENCES transactions(reference),
            refund_status TEXT DEFAULT 'Pending',
            submitted_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    ''')
    conn.execute('''
        CREATE TABLE IF NOT EXISTS reset_tokens (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            email TEXT NOT NULL,
            token TEXT NOT NULL,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    ''')
    conn.execute('''
        CREATE TABLE IF NOT EXISTS events (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            event_id TEXT UNIQUE NOT NULL,
            name TEXT NOT NULL,
            fighter1 TEXT NOT NULL,
            fighter2 TEXT NOT NULL,
            fighter1_record TEXT DEFAULT '0-0-0',
            fighter2_record TEXT DEFAULT '0-0-0',
            fighter1_pic TEXT,
            fighter2_pic TEXT,
            date TEXT NOT NULL,
            venue TEXT NOT NULL,
            weight_class TEXT DEFAULT 'Heavyweight',
            featured INTEGER NOT NULL DEFAULT 0,
            event_image TEXT,
            price_ringside REAL NOT NULL DEFAULT 150,
            price_vip REAL NOT NULL DEFAULT 100,
            price_general REAL NOT NULL DEFAULT 75
        )
    ''')
    conn.execute('''
        CREATE TABLE IF NOT EXISTS fighters (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL,
            nickname TEXT,
            division TEXT DEFAULT 'Heavyweight',
            record TEXT DEFAULT '0-0-0',
            rank_label TEXT DEFAULT 'Contender',
            power INTEGER DEFAULT 80,
            speed INTEGER DEFAULT 80,
            photo TEXT,
            bio TEXT
        )
    ''')

    # Migrate events columns if missing
    ev_cols = [r[1] for r in conn.execute("PRAGMA table_info(events)").fetchall()]
    for col, defval in [
        ('fighter1_record', "'0-0-0'"), ('fighter2_record', "'0-0-0'"),
        ('fighter1_pic', 'NULL'), ('fighter2_pic', 'NULL'),
        ('weight_class', "'Heavyweight'"), ('featured', '0'), ('event_image', 'NULL'), ('upcoming', '0')
    ]:
        if col not in ev_cols:
            conn.execute(f'ALTER TABLE events ADD COLUMN {col} TEXT DEFAULT {defval}')

    # Migrate transactions columns if missing
    t_cols = [r[1] for r in conn.execute("PRAGMA table_info(transactions)").fetchall()]
    if 'seat_label' not in t_cols:
        conn.execute('ALTER TABLE transactions ADD COLUMN seat_label TEXT')
    if 'event_id' not in t_cols:
        conn.execute('ALTER TABLE transactions ADD COLUMN event_id TEXT')

    # Seed default events if empty
    if not conn.execute('SELECT id FROM events LIMIT 1').fetchone():
        default_events = [
            ('championship-showdown', 'Championship Showdown',
             'Mike "Thunder" Johnson', 'Carlos "El Toro" Rodriguez',
             '28-0-0 (22 KO)', '26-1-0 (20 KO)', None, None,
             'March 15, 2026 • 8:00 PM EST', 'Madison Square Garden, New York, NY',
             'Heavyweight', 1, None, 150, 100, 75),
            ('battle-for-glory', 'Battle for Glory',
             'Alex "The Beast" Chen', 'Marcus "Lightning" Webb',
             '22-3-0 (18 KO)', '24-2-0 (16 KO)', None, None,
             'April 22, 2026 • 9:00 PM PST', 'MGM Grand Garden Arena, Las Vegas, NV',
             'Middleweight', 0, None, 120, 80, 50),
            ('uk-championship-night', 'UK Championship Night',
             'James "Bull" Thompson', 'Vladimir "The Russian" Kozlov',
             '30-1-0 (25 KO)', '27-4-0 (21 KO)', None, None,
             'May 10, 2026 • 7:00 PM GMT', 'The O2 Arena, London, UK',
             'Light Heavyweight', 1, None, 130, 90, 65),
            ('brooklyn-brawl', 'Brooklyn Brawl',
             'Shawn "Sugar" Porter', 'Keith "One Time" Thurman',
             '31-4-1 (17 KO)', '30-1-0 (22 KO)', None, None,
             'June 5, 2026 • 8:00 PM EST', 'Barclays Center, Brooklyn, NY',
             'Welterweight', 0, None, 110, 75, 45),
        ]
        conn.executemany('''
            INSERT OR IGNORE INTO events
            (event_id, name, fighter1, fighter2, fighter1_record, fighter2_record,
             fighter1_pic, fighter2_pic, date, venue, weight_class, featured, event_image,
             price_ringside, price_vip, price_general)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ''', default_events)

    # Seed default fighters if empty
    if not conn.execute('SELECT id FROM fighters LIMIT 1').fetchone():
        conn.executemany('''
            INSERT INTO fighters (name, nickname, division, record, rank_label, power, speed, bio)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        ''', [
            ('Mike Johnson', 'Thunder', 'Heavyweight', '28-0-0 (22 KO)', 'Champion', 95, 82,
             'Undefeated heavyweight champion known for devastating knockout power.'),
            ('Carlos Ruiz', 'Lightning', 'Welterweight', '24-2-0 (18 KO)', 'Contender', 88, 94,
             'Lightning-fast welterweight contender with elite hand speed.'),
            ('Sarah Chen', 'Storm', 'Lightweight', '15-0-0 (12 KO)', 'Rising Star', 78, 96,
             'Undefeated rising star with exceptional speed and technique.'),
        ])

    # Admins table
    cols = [r[1] for r in conn.execute("PRAGMA table_info(admins)").fetchall()]
    if 'email' not in cols:
        conn.execute('DROP TABLE IF EXISTS admins')
        conn.execute('''
            CREATE TABLE admins (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                email TEXT UNIQUE NOT NULL,
                password TEXT NOT NULL
            )
        ''')

    # Seed a default admin if none exists
    if not conn.execute('SELECT id FROM admins LIMIT 1').fetchone():
        conn.execute(
            "INSERT INTO admins (email, password) VALUES (?, ?)",
            ('admin@apexpredator.com', 'Admin@2026')
        )

    conn.commit()
    conn.close()


init_db()


# ── Public routes ──────────────────────────────────────────────────────────────

@app.route('/')
def index():
    user = None
    if 'user_id' in session:
        conn = get_db_connection()
        user = conn.execute('SELECT * FROM users WHERE id = ?', (session['user_id'],)).fetchone()
        conn.close()
    events = list(get_events().values())
    return render_template('homepage.html', user=user, events=events)


@app.route('/signup', methods=['POST'])
def signup():
    first_name = request.form.get('first_name')
    last_name  = request.form.get('last_name')
    email      = request.form.get('email')
    password   = request.form.get('password')
    conn = get_db_connection()
    try:
        conn.execute('INSERT INTO users (first_name, last_name, email, password) VALUES (?, ?, ?, ?)',
                     (first_name, last_name, email, password))
        conn.commit()
        flash("Registration successful! Please login to continue.", "success")
        return redirect(url_for('index'))
    except sqlite3.IntegrityError:
        flash("Error: This email is already registered.", "danger")
        return redirect(url_for('index'))
    finally:
        conn.close()


@app.route('/login', methods=['POST'])
def login():
    email    = request.form.get('email')
    password = request.form.get('password')

    conn = get_db_connection()

    # Check admins first — if admin credentials are entered anywhere, go to dashboard
    admin = conn.execute('SELECT * FROM admins WHERE email = ? AND password = ?',
                         (email, password)).fetchone()
    if admin:
        conn.close()
        session['admin_id'] = admin['id']
        return redirect(url_for('admin_dashboard'))

    # Regular user check
    user = conn.execute('SELECT * FROM users WHERE email = ? AND password = ?',
                        (email, password)).fetchone()
    conn.close()
    if user:
        session['user_id']    = user['id']
        session['user_name']  = f"{user['first_name']} {user['last_name']}"
        session['user_email'] = user['email']
        flash(f"Welcome back, {user['first_name']}!", "success")
        return redirect(url_for('index'))

    flash("Invalid email or password.", "danger")
    return redirect(url_for('index'))


@app.route('/logout')
def logout():
    session.clear()
    flash("You have been logged out.", "success")
    return redirect(url_for('index'))


@app.route('/fighters.html')
def fighters():
    user = None
    if 'user_id' in session:
        conn = get_db_connection()
        user = conn.execute('SELECT * FROM users WHERE id = ?', (session['user_id'],)).fetchone()
        conn.close()
    conn = get_db_connection()
    fighters_list = conn.execute('SELECT * FROM fighters ORDER BY id ASC').fetchall()
    conn.close()
    return render_template('fighters.html', user=user, fighters=fighters_list)


@app.route('/tickets.html')
def tickets():
    user = None
    if 'user_id' in session:
        conn = get_db_connection()
        user = conn.execute('SELECT * FROM users WHERE id = ?', (session['user_id'],)).fetchone()
        conn.close()
    events = list(get_events().values())
    return render_template('tickets.html', user=user, events=events)


@app.route('/buy_ticket', methods=['POST'])
def buy_ticket():
    if 'user_id' not in session:
        flash("Please login to book tickets.", "danger")
        return redirect(url_for('index'))

    event_name    = request.form.get('event_name')
    event_date    = request.form.get('event_date')
    venue         = request.form.get('venue')
    ticket_type   = request.form.get('ticket_type')
    quantity      = int(request.form.get('quantity', 1))
    price_each    = float(request.form.get('price_each', 0))
    total_price   = price_each * quantity
    purchase_date = datetime.now().strftime('%Y-%m-%d %H:%M')

    conn = get_db_connection()
    conn.execute('''
        INSERT INTO transactions (user_id, item, event_date, venue, ticket_type, quantity, price, date, status)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
    ''', (session['user_id'], event_name, event_date, venue, ticket_type,
          quantity, total_price, purchase_date, 'Confirmed'))
    conn.commit()
    conn.close()

    flash(f"Booking confirmed! {quantity}x {ticket_type} ticket(s) for {event_name}.", "success")
    return redirect(url_for('profile'))


@app.route('/contact.html')
def contact():
    user = None
    if 'user_id' in session:
        conn = get_db_connection()
        user = conn.execute('SELECT * FROM users WHERE id = ?', (session['user_id'],)).fetchone()
        conn.close()
    return render_template('contact.html', user=user)


@app.route('/contact', methods=['POST'])
def contact_submit():
    if 'user_id' not in session:
        flash("Please login to send a message.", "danger")
        return redirect(url_for('index'))
    name    = request.form.get('name')
    email   = request.form.get('email')
    phone   = request.form.get('phone')
    subject = request.form.get('subject')
    message = request.form.get('message')
    refund_ref = request.form.get('refund_ref', '').strip() or None
    conn = get_db_connection()
    # Prevent duplicate refund requests for the same booking ref
    if refund_ref:
        existing = conn.execute(
            "SELECT id FROM contact_messages WHERE refund_ref = ? AND refund_status != 'Rejected'",
            (refund_ref,)
        ).fetchone()
        if existing:
            conn.close()
            flash("A refund request for this booking reference has already been submitted.", "danger")
            return redirect(url_for('contact'))
    conn.execute(
        'INSERT INTO contact_messages (name, email, phone, subject, message, userID, refund_ref, refund_status) VALUES (?, ?, ?, ?, ?, ?, ?, ?)',
        (name, email, phone, subject, message, session['user_id'], refund_ref, 'Pending' if refund_ref else None)
    )
    conn.commit()
    conn.close()
    flash("Your message has been sent! We'll get back to you soon.", "success")
    return redirect(url_for('contact'))


@app.route('/profile')
def profile():
    if 'user_id' not in session:
        flash("Please login to view your profile.", "danger")
        return redirect(url_for('index'))
    conn = get_db_connection()
    user = conn.execute('SELECT * FROM users WHERE id = ?', (session['user_id'],)).fetchone()
    transactions = conn.execute(
        'SELECT * FROM transactions WHERE user_id = ? ORDER BY id DESC', (session['user_id'],)
    ).fetchall()
    conn.close()
    return render_template('profile.html', user=user, transactions=transactions)


@app.route('/profile/upload_pic', methods=['POST'])
def upload_pic():
    if 'user_id' not in session:
        return redirect(url_for('index'))
    file = request.files.get('profile_pic')
    if file and allowed_file(file.filename):
        filename = secure_filename(f"user_{session['user_id']}_{file.filename}")
        filepath = os.path.join(app.config['UPLOAD_FOLDER'], filename)
        file.save(filepath)
        conn = get_db_connection()
        conn.execute('UPDATE users SET profile_pic = ? WHERE id = ?',
                     (filename, session['user_id']))
        conn.commit()
        conn.close()
        flash("Profile picture updated.", "success")
    else:
        flash("Invalid file. Use PNG, JPG, GIF or WEBP.", "danger")
    return redirect(url_for('profile'))


@app.route('/profile/remove_pic', methods=['POST'])
def remove_pic():
    if 'user_id' not in session:
        return redirect(url_for('index'))
    conn = get_db_connection()
    user = conn.execute('SELECT profile_pic FROM users WHERE id = ?', (session['user_id'],)).fetchone()
    if user['profile_pic']:
        filepath = os.path.join(app.config['UPLOAD_FOLDER'], user['profile_pic'])
        if os.path.exists(filepath):
            os.remove(filepath)
        conn.execute('UPDATE users SET profile_pic = NULL WHERE id = ?', (session['user_id'],))
        conn.commit()
    conn.close()
    flash("Profile picture removed.", "success")
    return redirect(url_for('profile'))


@app.route('/profile/cancel/<int:transaction_id>', methods=['POST'])
def cancel_ticket(transaction_id):
    if 'user_id' not in session:
        return redirect(url_for('index'))
    conn = get_db_connection()
    # Make sure the ticket belongs to this user
    t = conn.execute(
        'SELECT * FROM transactions WHERE id = ? AND user_id = ?',
        (transaction_id, session['user_id'])
    ).fetchone()
    if t and t['status'] != 'Cancelled':
        conn.execute(
            "UPDATE transactions SET status = 'Cancelled' WHERE id = ?",
            (transaction_id,)
        )
        conn.commit()
        flash("Booking cancelled successfully.", "success")
    else:
        flash("Unable to cancel this booking.", "danger")
    conn.close()
    return redirect(url_for('profile'))


@app.route('/homepage.html')
def go_home():
    return redirect(url_for('index'))


# ── Seat selection ─────────────────────────────────────────────────────────────

def get_events():
    """Return events dict from DB, keyed by event_id slug."""
    conn = get_db_connection()
    rows = conn.execute('SELECT * FROM events').fetchall()
    # Build a name->photo lookup from fighters table
    fighter_photos = {}
    for f in conn.execute('SELECT name, photo FROM fighters').fetchall():
        if f['photo']:
            fighter_photos[f['name']] = f['photo']
    conn.close()
    result = {}
    for r in rows:
        f1_pic = r['fighter1_pic'] or fighter_photos.get(r['fighter1'])
        f2_pic = r['fighter2_pic'] or fighter_photos.get(r['fighter2'])
        result[r['event_id']] = {
            'id': r['event_id'],
            'name': r['name'],
            'fighter1': r['fighter1'],
            'fighter2': r['fighter2'],
            'fighter1_record': r['fighter1_record'] or '0-0-0',
            'fighter2_record': r['fighter2_record'] or '0-0-0',
            'fighter1_pic': f1_pic,
            'fighter2_pic': f2_pic,
            'date': r['date'],
            'venue': r['venue'],
            'weight_class': r['weight_class'] or 'Heavyweight',
            'featured': bool(int(r['featured'] or 0)),
            'upcoming': bool(int(r['upcoming'] or 0)) if 'upcoming' in r.keys() else False,
            'event_image': r['event_image'],
            'prices': {'ringside': r['price_ringside'], 'vip': r['price_vip'], 'general': r['price_general']}
        }
    return result


@app.route('/seats/<event_id>')
def seats(event_id):
    if 'user_id' not in session:
        flash("Please login to select seats.", "danger")
        return redirect(url_for('index'))
    event = get_events().get(event_id)
    if not event:
        flash("Event not found.", "danger")
        return redirect(url_for('tickets'))
    conn = get_db_connection()
    user = conn.execute('SELECT * FROM users WHERE id = ?', (session['user_id'],)).fetchone()
    booked = [r['seat_label'] for r in conn.execute(
        "SELECT seat_label FROM transactions WHERE event_id = ? AND status != 'Cancelled'", (event_id,)
    ).fetchall()]
    conn.close()
    return render_template('seats.html', event=event, user=user, booked_seats=booked)


@app.route('/book-seat', methods=['POST'])
def book_seat():
    if 'user_id' not in session:
        return jsonify({'error': 'Not logged in'}), 401
    data = request.get_json()
    event_id      = data.get('event_id')
    seat_label    = data.get('seat_label')
    ticket_type   = data.get('ticket_type')
    payment_method = data.get('payment_method', 'cash')
    event = get_events().get(event_id)
    if not event:
        return jsonify({'error': 'Event not found'}), 404
    price = event['prices'].get(ticket_type, 0)
    conn = get_db_connection()
    taken = conn.execute(
        "SELECT id FROM transactions WHERE event_id = ? AND seat_label = ? AND status != 'Cancelled'",
        (event_id, seat_label)
    ).fetchone()
    if taken:
        conn.close()
        return jsonify({'error': 'Seat already booked'}), 409
    purchase_date = datetime.now().strftime('%Y-%m-%d %H:%M')
    chars    = string.ascii_uppercase + string.digits
    specials = '#@$%&!'
    token    = ''.join(random.choices(chars, k=4)) + random.choice(specials) + ''.join(random.choices(chars, k=2)) + random.choice(specials)
    ref = f"APX-{token}"
    status = 'Confirmed'
    conn.execute('''
        INSERT INTO transactions
        (user_id, item, event_date, venue, ticket_type, seat_label, event_id, quantity, price, date, status, reference)
        VALUES (?, ?, ?, ?, ?, ?, ?, 1, ?, ?, ?, ?)
    ''', (session['user_id'], event['name'], event['date'], event['venue'],
          ticket_type, seat_label, event_id, price, purchase_date, status, ref))
    conn.commit()
    conn.close()

    # Silently record to PayMongo so it shows in your dashboard
    try:
        price_php   = int(price * 100)
        description = f"{event['name']} - {seat_label} ({ticket_type.title()}) [{payment_method.upper()}]"
        auth        = base64.b64encode(f"{PAYMONGO_SECRET_KEY}:".encode()).decode()
        base_url    = request.host_url.rstrip('/')
        payload = {"data": {"attributes": {
            "amount": price_php, "currency": "PHP",
            "description": description,
            "remarks": f"Ref: {ref} | Method: {payment_method}",
            "success_url": f"{base_url}/",
            "cancel_url":  f"{base_url}/",
            "payment_method_types": ["gcash", "maya", "card", "dob", "dob_ubp"]
        }}}
        req.post("https://api.paymongo.com/v1/links", json=payload,
            headers={"Authorization": f"Basic {auth}", "Content-Type": "application/json"},
            timeout=5)
    except Exception:
        pass  # Don't fail the booking if PayMongo recording fails

    return jsonify({
        'ref': ref, 'booked_on': purchase_date,
        'event': event['name'], 'venue': event['venue'],
        'date': event['date'], 'seat': seat_label,
        'type': ticket_type.title(), 'price': price,
        'status': status, 'payment_method': payment_method
    })


# ── PayMongo ───────────────────────────────────────────────────────────────────

@app.route('/paymongo/create', methods=['POST'])
def paymongo_create():
    if 'user_id' not in session:
        return jsonify({'error': 'Not logged in'}), 401
    data        = request.get_json()
    event_id    = data.get('event_id')
    seat_label  = data.get('seat_label')
    ticket_type = data.get('ticket_type')
    payment_method = data.get('payment_method', 'gcash')
    event = get_events().get(event_id)
    if not event:
        return jsonify({'error': 'Event not found'}), 404
    conn = get_db_connection()
    taken = conn.execute(
        "SELECT id FROM transactions WHERE event_id = ? AND seat_label = ? AND status != 'Cancelled'",
        (event_id, seat_label)
    ).fetchone()
    conn.close()
    if taken:
        return jsonify({'error': 'Seat already booked'}), 409
    price_php   = int(event['prices'].get(ticket_type, 0) * 100)
    description = f"{event['name']} - {seat_label} ({ticket_type.title()})"
    session['pending_booking'] = {
        'event_id': event_id, 'seat_label': seat_label,
        'ticket_type': ticket_type, 'price': event['prices'].get(ticket_type, 0),
        'payment_method': payment_method
    }
    auth     = base64.b64encode(f"{PAYMONGO_SECRET_KEY}:".encode()).decode()
    base_url = request.host_url.rstrip('/')
    # Use gcash for GCash option, maya for PayMongo option
    pm_type  = "gcash" if payment_method == "gcash" else "maya"
    payload  = {"data": {"attributes": {
        "billing": {
            "name":  session.get('user_name', 'Customer'),
            "email": session.get('user_email', 'customer@example.com'),
            "phone": session.get('user_phone', '')
        },
        "line_items": [{
            "currency":    "PHP",
            "amount":      price_php,
            "description": description,
            "name":        f"{event['name']} — {seat_label}",
            "quantity":    1
        }],
        "payment_method_types": [pm_type],
        "success_url": f"{base_url}/paymongo/success",
        "cancel_url":  f"{base_url}/seats/{event_id}",
        "description": description
    }}}
    resp = req.post(
        "https://api.paymongo.com/v1/checkout_sessions",
        json=payload,
        headers={"Authorization": f"Basic {auth}", "Content-Type": "application/json"}
    )
    if resp.status_code not in (200, 201):
        return jsonify({'error': 'PayMongo error', 'details': resp.json()}), 500
    checkout_url = resp.json()['data']['attributes']['checkout_url']
    return jsonify({'checkout_url': checkout_url})


@app.route('/paymongo/success')
def paymongo_success():
    if 'user_id' not in session:
        return redirect(url_for('index'))
    booking = session.pop('pending_booking', None)
    if not booking:
        flash("Payment received but booking info was lost. Please contact support.", "danger")
        return redirect(url_for('tickets'))
    event = get_events().get(booking['event_id'])
    if not event:
        flash("Event not found.", "danger")
        return redirect(url_for('tickets'))
    conn = get_db_connection()
    taken = conn.execute(
        "SELECT id FROM transactions WHERE event_id = ? AND seat_label = ? AND status != 'Cancelled'",
        (booking['event_id'], booking['seat_label'])
    ).fetchone()
    if taken:
        conn.close()
        flash("That seat was already booked. Please contact support.", "danger")
        return redirect(url_for('tickets'))
    purchase_date = datetime.now().strftime('%Y-%m-%d %H:%M')
    chars    = string.ascii_uppercase + string.digits
    specials = '#@$%&!'
    token    = ''.join(random.choices(chars, k=4)) + random.choice(specials) + ''.join(random.choices(chars, k=2)) + random.choice(specials)
    pm_ref   = f"APX-{token}"
    conn.execute('''
        INSERT INTO transactions
        (user_id, item, event_date, venue, ticket_type, seat_label, event_id, quantity, price, date, status, reference)
        VALUES (?, ?, ?, ?, ?, ?, ?, 1, ?, ?, 'Confirmed', ?)
    ''', (session['user_id'], event['name'], event['date'], event['venue'],
          booking['ticket_type'], booking['seat_label'], booking['event_id'],
          booking['price'], purchase_date, pm_ref))
    conn.commit()
    conn.close()
    flash(f"Payment successful! Your seat {booking['seat_label']} is confirmed.", "success")
    return redirect(url_for('tickets'))


@app.route('/forgot-password', methods=['GET', 'POST'])
def forgot_password():
    if request.method == 'POST':
        email = request.form.get('email')
        conn = get_db_connection()
        user = conn.execute('SELECT * FROM users WHERE email = ?', (email,)).fetchone()
        if user:
            token = secrets.token_urlsafe(32)
            conn.execute('DELETE FROM reset_tokens WHERE email = ?', (email,))
            conn.execute('INSERT INTO reset_tokens (email, token) VALUES (?, ?)', (email, token))
            conn.commit()
            conn.close()
            reset_link = url_for('reset_password', token=token, _external=True)
            flash(f"Reset link ready — copy and open: {reset_link}", "success")
        else:
            conn.close()
            flash("No account found with that email.", "danger")
    return render_template('forgot_password.html')


@app.route('/reset-password/<token>', methods=['GET', 'POST'])
def reset_password(token):
    conn = get_db_connection()
    record = conn.execute('SELECT * FROM reset_tokens WHERE token = ?', (token,)).fetchone()
    if not record:
        conn.close()
        flash("Invalid or expired reset link.", "danger")
        return redirect(url_for('index'))
    if request.method == 'POST':
        new_password = request.form.get('password')
        confirm      = request.form.get('confirm')
        if new_password != confirm:
            conn.close()
            flash("Passwords do not match.", "danger")
            return render_template('reset_password.html', token=token)
        conn.execute('UPDATE users SET password = ? WHERE email = ?', (new_password, record['email']))
        conn.execute('DELETE FROM reset_tokens WHERE token = ?', (token,))
        conn.commit()
        conn.close()
        flash("Password updated! Please login.", "success")
        return redirect(url_for('index'))
    conn.close()
    return render_template('reset_password.html', token=token)


@app.route('/google-login')
def google_login():
    # Google OAuth requires a Google Cloud project with OAuth credentials.
    # Until configured, redirect to login with a helpful message.
    flash("Google login is not configured yet. Please use email and password.", "danger")
    return redirect(url_for('index'))


# ── Admin routes ───────────────────────────────────────────────────────────────

@app.route('/admin/login', methods=['GET', 'POST'])
def admin_login():
    if request.method == 'POST':
        email    = request.form.get('email')
        password = request.form.get('password')
        conn = get_db_connection()
        admin = conn.execute(
            'SELECT * FROM admins WHERE email = ? AND password = ?', (email, password)
        ).fetchone()
        conn.close()
        if admin:
            session['admin_id'] = admin['id']
            return redirect(url_for('admin_dashboard'))
        flash("Invalid admin credentials.", "danger")
    return render_template('admin_login.html')


@app.route('/admin/dashboard')
def admin_dashboard():
    if 'admin_id' not in session:
        return redirect(url_for('admin_login'))
    conn = get_db_connection()
    orders = conn.execute('''
        SELECT t.*, u.first_name, u.last_name, u.email as user_email
        FROM transactions t
        JOIN users u ON t.user_id = u.id
        ORDER BY t.id DESC
    ''').fetchall()
    messages = conn.execute(
        'SELECT * FROM contact_messages ORDER BY submitted_at DESC'
    ).fetchall()
    users = conn.execute('SELECT * FROM users ORDER BY id DESC').fetchall()
    total_revenue = conn.execute(
        'SELECT SUM(price) as total FROM transactions'
    ).fetchone()['total'] or 0
    admins = conn.execute('SELECT * FROM admins ORDER BY id ASC').fetchall()
    fighters_list = conn.execute('SELECT * FROM fighters ORDER BY id ASC').fetchall()
    conn.close()
    events_list = list(get_events().values())
    return render_template('admin_dashboard.html',
                           orders=orders,
                           messages=messages,
                           users=users,
                           total_revenue=total_revenue,
                           events=events_list,
                           admins=admins,
                           fighters=fighters_list)


@app.route('/admin/event/add', methods=['POST'])
def admin_add_event():
    if 'admin_id' not in session:
        return redirect(url_for('admin_login'))
    import re
    name         = request.form.get('name', '').strip()
    fighter1     = request.form.get('fighter1', '').strip()
    fighter2     = request.form.get('fighter2', '').strip()
    f1_record    = request.form.get('fighter1_record', '0-0-0').strip()
    f2_record    = request.form.get('fighter2_record', '0-0-0').strip()
    date         = request.form.get('date', '').strip()
    venue        = request.form.get('venue', '').strip()
    weight_class = request.form.get('weight_class', 'Heavyweight').strip()
    featured     = 1 if request.form.get('featured') else 0
    upcoming     = 1 if request.form.get('upcoming') else 0
    p_ringside   = float(request.form.get('price_ringside', 150))
    p_vip        = float(request.form.get('price_vip', 100))
    p_general    = float(request.form.get('price_general', 75))
    event_id     = re.sub(r'[^a-z0-9]+', '-', name.lower()).strip('-')

    def save_upload(field):
        f = request.files.get(field)
        if f and allowed_file(f.filename):
            fname = secure_filename(f'{event_id}_{field}_{f.filename}')
            f.save(os.path.join(app.config['UPLOAD_FOLDER'], fname))
            return fname
        return None

    event_image  = save_upload('event_image')
    fighter1_pic = save_upload('fighter1_pic')
    fighter2_pic = save_upload('fighter2_pic')

    conn = get_db_connection()
    try:
        conn.execute('''
            INSERT INTO events
            (event_id, name, fighter1, fighter2, fighter1_record, fighter2_record,
             fighter1_pic, fighter2_pic, date, venue, weight_class, featured, upcoming, event_image,
             price_ringside, price_vip, price_general)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ''', (event_id, name, fighter1, fighter2, f1_record, f2_record,
              fighter1_pic, fighter2_pic, date, venue, weight_class, featured, upcoming,
              event_image, p_ringside, p_vip, p_general))
        conn.commit()
        flash(f'Event "{name}" added successfully.', 'success')
    except Exception as e:
        flash(f'Error adding event: {e}', 'danger')
    finally:
        conn.close()
    return redirect(url_for('admin_dashboard') + '#events')


@app.route('/admin/event/delete/<event_id>', methods=['POST'])
def admin_delete_event(event_id):
    if 'admin_id' not in session:
        return redirect(url_for('admin_login'))
    conn = get_db_connection()
    conn.execute('DELETE FROM events WHERE event_id = ?', (event_id,))
    conn.commit()
    conn.close()
    flash('Event deleted.', 'success')
    return redirect(url_for('admin_dashboard') + '#events')


@app.route('/admin/event/edit', methods=['POST'])
def admin_edit_event():
    if 'admin_id' not in session:
        return redirect(url_for('admin_login'))
    event_id     = request.form.get('event_id', '').strip()
    name         = request.form.get('name', '').strip()
    fighter1     = request.form.get('fighter1', '').strip()
    fighter2     = request.form.get('fighter2', '').strip()
    f1_record    = request.form.get('fighter1_record', '0-0-0').strip()
    f2_record    = request.form.get('fighter2_record', '0-0-0').strip()
    date         = request.form.get('date', '').strip()
    venue        = request.form.get('venue', '').strip()
    weight_class = request.form.get('weight_class', 'Heavyweight').strip()
    featured     = 1 if request.form.get('featured') else 0
    upcoming     = 1 if request.form.get('upcoming') else 0
    p_ringside   = float(request.form.get('price_ringside', 150))
    p_vip        = float(request.form.get('price_vip', 100))
    p_general    = float(request.form.get('price_general', 75))
    conn = get_db_connection()
    try:
        conn.execute('''
            UPDATE events SET
              name=?, fighter1=?, fighter2=?, fighter1_record=?, fighter2_record=?,
              date=?, venue=?, weight_class=?, featured=?, upcoming=?,
              price_ringside=?, price_vip=?, price_general=?
            WHERE event_id=?
        ''', (name, fighter1, fighter2, f1_record, f2_record,
              date, venue, weight_class, featured, upcoming,
              p_ringside, p_vip, p_general, event_id))
        conn.commit()
        flash(f'Event "{name}" updated.', 'success')
    except Exception as e:
        flash(f'Error updating event: {e}', 'danger')
    finally:
        conn.close()
    return redirect(url_for('admin_dashboard') + '#events')


@app.route('/admin/event/update-fighter-pic', methods=['POST'])
def admin_update_fighter_pic():
    if 'admin_id' not in session:
        return redirect(url_for('admin_login'))
    event_id = request.form.get('event_id')
    field    = request.form.get('field')  # 'fighter1_pic' or 'fighter2_pic'
    if field not in ('fighter1_pic', 'fighter2_pic'):
        flash('Invalid field.', 'danger')
        return redirect(url_for('admin_dashboard') + '#events')
    f = request.files.get('pic')
    if f and allowed_file(f.filename):
        fname = secure_filename(f'{event_id}_{field}_{f.filename}')
        f.save(os.path.join(app.config['UPLOAD_FOLDER'], fname))
        conn = get_db_connection()
        conn.execute(f'UPDATE events SET {field} = ? WHERE event_id = ?', (fname, event_id))
        conn.commit()
        conn.close()
        flash('Fighter picture updated.', 'success')
    else:
        flash('Invalid file.', 'danger')
    return redirect(url_for('admin_dashboard') + '#events')


@app.route('/admin/event/remove-fighter-pic', methods=['POST'])
def admin_remove_fighter_pic():
    if 'admin_id' not in session:
        return redirect(url_for('admin_login'))
    event_id = request.form.get('event_id')
    field    = request.form.get('field')
    if field not in ('fighter1_pic', 'fighter2_pic'):
        flash('Invalid field.', 'danger')
        return redirect(url_for('admin_dashboard') + '#events')
    conn = get_db_connection()
    row = conn.execute(f'SELECT {field} FROM events WHERE event_id = ?', (event_id,)).fetchone()
    if row and row[field]:
        fp = os.path.join(app.config['UPLOAD_FOLDER'], row[field])
        if os.path.exists(fp):
            os.remove(fp)
    conn.execute(f'UPDATE events SET {field} = NULL WHERE event_id = ?', (event_id,))
    conn.commit()
    conn.close()
    flash('Fighter picture removed.', 'success')
    return redirect(url_for('admin_dashboard') + '#events')


@app.route('/admin/order/update', methods=['POST'])
def admin_update_order():
    if 'admin_id' not in session:
        return redirect(url_for('admin_login'))
    order_id = request.form.get('order_id')
    status   = request.form.get('status')
    conn = get_db_connection()
    conn.execute('UPDATE transactions SET status = ? WHERE id = ?', (status, order_id))
    conn.commit()
    conn.close()
    flash("Order status updated.", "success")
    return redirect(url_for('admin_dashboard'))


@app.route('/admin/refund/approve/<int:message_id>', methods=['POST'])
def admin_approve_refund(message_id):
    if 'admin_id' not in session:
        return redirect(url_for('admin_login'))
    conn = get_db_connection()
    msg = conn.execute('SELECT * FROM contact_messages WHERE id = ?', (message_id,)).fetchone()
    if msg and msg['refund_ref']:
        conn.execute("UPDATE transactions SET status = 'Cancelled' WHERE reference = ?", (msg['refund_ref'],))
        conn.execute("UPDATE contact_messages SET refund_status = 'Approved' WHERE id = ?", (message_id,))
        conn.commit()
        flash(f"Refund approved for booking {msg['refund_ref']}.", "success")
    else:
        flash("Refund request not found or has no booking reference.", "danger")
    conn.close()
    return redirect(url_for('admin_dashboard'))


@app.route('/admin/message/delete/<int:message_id>', methods=['POST'])
def admin_delete_message(message_id):
    if 'admin_id' not in session:
        return redirect(url_for('admin_login'))
    conn = get_db_connection()
    conn.execute('DELETE FROM contact_messages WHERE id = ?', (message_id,))
    conn.commit()
    conn.close()
    flash("Message deleted.", "success")
    return redirect(url_for('admin_dashboard'))


@app.route('/admin/order/delete/<int:order_id>', methods=['POST'])
def admin_delete_order(order_id):
    if 'admin_id' not in session:
        return redirect(url_for('admin_login'))
    conn = get_db_connection()
    conn.execute('DELETE FROM transactions WHERE id = ?', (order_id,))
    conn.commit()
    conn.close()
    flash("Order deleted.", "success")
    return redirect(url_for('admin_dashboard'))


@app.route('/admin/admin-account/update', methods=['POST'])
def admin_update_account():
    if 'admin_id' not in session:
        return redirect(url_for('admin_login'))
    target_id = request.form.get('admin_id')
    email     = request.form.get('email', '').strip()
    password  = request.form.get('password', '').strip()
    conn = get_db_connection()
    # Check email not taken by another admin
    existing = conn.execute(
        'SELECT id FROM admins WHERE email = ? AND id != ?', (email, target_id)
    ).fetchone()
    if existing:
        conn.close()
        flash('That email is already used by another admin.', 'danger')
        return redirect(url_for('admin_dashboard') + '#settings')
    if password:
        conn.execute('UPDATE admins SET email = ?, password = ? WHERE id = ?',
                     (email, password, target_id))
    else:
        conn.execute('UPDATE admins SET email = ? WHERE id = ?', (email, target_id))
    conn.commit()
    conn.close()
    flash('Admin account updated.', 'success')
    return redirect(url_for('admin_dashboard') + '#settings')


@app.route('/admin/admin-account/add', methods=['POST'])
def admin_add_account():
    if 'admin_id' not in session:
        return redirect(url_for('admin_login'))
    email    = request.form.get('email', '').strip()
    password = request.form.get('password', '').strip()
    conn = get_db_connection()
    try:
        conn.execute('INSERT INTO admins (email, password) VALUES (?, ?)', (email, password))
        conn.commit()
        flash(f'Admin "{email}" added.', 'success')
    except Exception:
        flash('Email already exists.', 'danger')
    finally:
        conn.close()
    return redirect(url_for('admin_dashboard') + '#settings')


@app.route('/admin/admin-account/delete/<int:target_id>', methods=['POST'])
def admin_delete_account(target_id):
    if 'admin_id' not in session:
        return redirect(url_for('admin_login'))
    if target_id == session['admin_id']:
        flash("You can't delete your own account.", 'danger')
        return redirect(url_for('admin_dashboard') + '#settings')
    conn = get_db_connection()
    conn.execute('DELETE FROM admins WHERE id = ?', (target_id,))
    conn.commit()
    conn.close()
    flash('Admin account deleted.', 'success')
    return redirect(url_for('admin_dashboard') + '#settings')


@app.route('/admin/fighter/add', methods=['POST'])
def admin_add_fighter():
    if 'admin_id' not in session:
        return redirect(url_for('admin_login'))
    name       = request.form.get('name', '').strip()
    nickname   = request.form.get('nickname', '').strip()
    division   = request.form.get('division', 'Heavyweight').strip()
    record     = request.form.get('record', '0-0-0').strip()
    rank_label = request.form.get('rank_label', 'Contender').strip()
    power      = int(request.form.get('power', 80))
    speed      = int(request.form.get('speed', 80))
    bio        = request.form.get('bio', '').strip()
    photo = None
    f = request.files.get('photo')
    if f and allowed_file(f.filename):
        fname = secure_filename(f'fighter_{name.replace(" ", "_")}_{f.filename}')
        f.save(os.path.join(app.config['UPLOAD_FOLDER'], fname))
        photo = fname
    conn = get_db_connection()
    conn.execute('''
        INSERT INTO fighters (name, nickname, division, record, rank_label, power, speed, photo, bio)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
    ''', (name, nickname, division, record, rank_label, power, speed, photo, bio))
    conn.commit()
    conn.close()
    flash(f'Fighter "{name}" added.', 'success')
    return redirect(url_for('admin_dashboard') + '#fighters')


@app.route('/admin/fighter/update-photo', methods=['POST'])
def admin_update_fighter_photo():
    if 'admin_id' not in session:
        return redirect(url_for('admin_login'))
    fighter_id = request.form.get('fighter_id')
    f = request.files.get('photo')
    if f and allowed_file(f.filename):
        fname = secure_filename(f'fighter_{fighter_id}_{f.filename}')
        f.save(os.path.join(app.config['UPLOAD_FOLDER'], fname))
        conn = get_db_connection()
        conn.execute('UPDATE fighters SET photo = ? WHERE id = ?', (fname, fighter_id))
        conn.commit()
        conn.close()
        flash('Fighter photo updated.', 'success')
    else:
        flash('Invalid file.', 'danger')
    return redirect(url_for('admin_dashboard') + '#fighters')


@app.route('/admin/fighter/remove-photo', methods=['POST'])
def admin_remove_fighter_photo():
    if 'admin_id' not in session:
        return redirect(url_for('admin_login'))
    fighter_id = request.form.get('fighter_id')
    conn = get_db_connection()
    row = conn.execute('SELECT photo FROM fighters WHERE id = ?', (fighter_id,)).fetchone()
    if row and row['photo']:
        fp = os.path.join(app.config['UPLOAD_FOLDER'], row['photo'])
        if os.path.exists(fp):
            os.remove(fp)
    conn.execute('UPDATE fighters SET photo = NULL WHERE id = ?', (fighter_id,))
    conn.commit()
    conn.close()
    flash('Fighter photo removed.', 'success')
    return redirect(url_for('admin_dashboard') + '#fighters')


@app.route('/admin/fighter/delete/<int:fighter_id>', methods=['POST'])
def admin_delete_fighter(fighter_id):
    if 'admin_id' not in session:
        return redirect(url_for('admin_login'))
    conn = get_db_connection()
    row = conn.execute('SELECT photo FROM fighters WHERE id = ?', (fighter_id,)).fetchone()
    if row and row['photo']:
        fp = os.path.join(app.config['UPLOAD_FOLDER'], row['photo'])
        if os.path.exists(fp):
            os.remove(fp)
    conn.execute('DELETE FROM fighters WHERE id = ?', (fighter_id,))
    conn.commit()
    conn.close()
    flash('Fighter deleted.', 'success')
    return redirect(url_for('admin_dashboard') + '#fighters')


@app.route('/admin/fighter/edit', methods=['POST'])
def admin_edit_fighter():
    if 'admin_id' not in session:
        return redirect(url_for('admin_login'))
    fighter_id = request.form.get('fighter_id')
    name       = request.form.get('name', '').strip()
    nickname   = request.form.get('nickname', '').strip()
    division   = request.form.get('division', '').strip()
    record     = request.form.get('record', '').strip()
    rank_label = request.form.get('rank_label', '').strip()
    power      = int(request.form.get('power', 80))
    speed      = int(request.form.get('speed', 80))
    bio        = request.form.get('bio', '').strip()

    conn = get_db_connection()
    try:
        # Handle optional new photo upload
        f = request.files.get('photo')
        if f and allowed_file(f.filename):
            fname = secure_filename(f'fighter_{fighter_id}_{f.filename}')
            f.save(os.path.join(app.config['UPLOAD_FOLDER'], fname))
            conn.execute('''
                UPDATE fighters SET name=?, nickname=?, division=?, record=?, rank_label=?,
                  power=?, speed=?, bio=?, photo=? WHERE id=?
            ''', (name, nickname, division, record, rank_label, power, speed, bio, fname, fighter_id))
        else:
            conn.execute('''
                UPDATE fighters SET name=?, nickname=?, division=?, record=?, rank_label=?,
                  power=?, speed=?, bio=? WHERE id=?
            ''', (name, nickname, division, record, rank_label, power, speed, bio, fighter_id))
        conn.commit()
        flash(f'Fighter "{name}" updated.', 'success')
    except Exception as e:
        flash(f'Error updating fighter: {e}', 'danger')
    finally:
        conn.close()
    return redirect(url_for('admin_dashboard') + '#fighters')


@app.route('/admin/logout')
def admin_logout():
    session.pop('admin_id', None)
    return redirect(url_for('index'))


if __name__ == '__main__':
    app.run(debug=True)
